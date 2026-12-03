"""FastAPI cloud application for Task 3: Cloud-Based Bus Pass System."""

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional
import uuid

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.autoscaler import autoscaler
from app.database import BusPass, BusRoute, ScalingEvent, get_db, init_db
from app.pass_service import (
    TIER_MULTIPLIERS,
    compute_authoritative_price,
    generate_pass_code,
    sign_bus_pass,
    verify_pass_signature,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="CodeAlpha - Cloud-Based Bus Pass System",
    description="Scalable online bus pass booking with anti-theft HMAC signing, anti-tamper pricing, and dynamic server auto-scaling.",
    version="1.0.0",
    lifespan=lifespan,
)

STATIC_DIR = Path(__file__).parent / "static"


class BookPassIn(BaseModel):
    passenger_name: str = Field(..., min_length=2, max_length=128)
    passenger_email: str = Field(..., min_length=5, max_length=256)
    route_code: str = Field(..., min_length=2, max_length=32)
    pass_tier: str = Field(..., description="SINGLE | DAILY | WEEKLY | MONTHLY_STUDENT | MONTHLY_REGULAR")
    promo_code: Optional[str] = Field(default=None, max_length=32)
    # Optional field simulating untrusted client-submitted price to verify server tamper protection
    client_quoted_price: Optional[float] = Field(default=None)


class VerifyPassIn(BaseModel):
    pass_code: str
    hmac_signature: str
    consume_ride: bool = False


class TrafficSpikeIn(BaseModel):
    concurrent_requests: int = Field(default=25, ge=1, le=200)


def _record_scaling_event(db: Session, ev: Optional[dict]) -> None:
    if not ev:
        return
    db.add(
        ScalingEvent(
            action=ev["action"],
            previous_replicas=ev["previous_replicas"],
            new_replicas=ev["new_replicas"],
            load_pct=ev["load_pct"],
            reason=ev["reason"],
        )
    )
    db.commit()


@app.get("/", response_class=HTMLResponse)
def home():
    return (STATIC_DIR / "index.html").read_text(encoding="utf-8")


@app.get("/health")
def health():
    snap = autoscaler.snapshot()
    return {
        "status": "healthy",
        "active_replicas": snap["active_healthy_replicas"],
        "avg_load_pct": snap["average_cpu_load_pct"],
    }


@app.get("/api/routes")
def list_routes(db: Session = Depends(get_db)):
    routes = db.query(BusRoute).order_by(BusRoute.route_code.asc()).all()
    return {
        "routes": [
            {
                "route_code": r.route_code,
                "origin": r.origin,
                "destination": r.destination,
                "distance_km": r.distance_km,
                "base_fare": r.base_fare,
            }
            for r in routes
        ],
        "tiers": TIER_MULTIPLIERS,
    }


@app.post("/api/passes/book")
def book_pass(payload: BookPassIn, db: Session = Depends(get_db)):
    route = db.query(BusRoute).filter(BusRoute.route_code == payload.route_code.upper().strip()).first()
    if not route:
        raise HTTPException(status_code=404, detail=f"Route '{payload.route_code}' not found.")

    try:
        auth_price, applied_promo = compute_authoritative_price(
            route=route,
            pass_tier=payload.pass_tier,
            promo_code=payload.promo_code,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # Reject client-side price tampering if client sent a forged quote
    if (
        payload.client_quoted_price is not None
        and abs(payload.client_quoted_price - auth_price) > 0.01
    ):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Incorrect pricing rejected: client quoted {payload.client_quoted_price:.2f}, "
                f"authoritative server price is {auth_price:.2f}."
            ),
        )

    dispatch = autoscaler.dispatch_request(load_increment=7.5)
    _record_scaling_event(db, dispatch.get("scaled_event"))

    pass_code = generate_pass_code()
    nonce = uuid.uuid4().hex[:16]
    sig = sign_bus_pass(
        pass_code=pass_code,
        passenger_email=payload.passenger_email,
        route_code=route.route_code,
        pass_tier=payload.pass_tier.upper().strip(),
        price=auth_price,
        validation_nonce=nonce,
    )

    bus_pass = BusPass(
        pass_code=pass_code,
        passenger_name=payload.passenger_name.strip(),
        passenger_email=payload.passenger_email.strip().lower(),
        route_code=route.route_code,
        pass_tier=payload.pass_tier.upper().strip(),
        authoritative_price=auth_price,
        promo_applied=applied_promo,
        validation_nonce=nonce,
        hmac_signature=sig,
        status="ACTIVE",
        served_by_node=dispatch["node_id"],
    )
    db.add(bus_pass)
    db.commit()
    db.refresh(bus_pass)

    return {
        "message": "Bus pass booked & cryptographically signed on the cloud.",
        "pass": {
            "pass_code": bus_pass.pass_code,
            "passenger_name": bus_pass.passenger_name,
            "passenger_email": bus_pass.passenger_email,
            "route_code": bus_pass.route_code,
            "pass_tier": bus_pass.pass_tier,
            "authoritative_price": bus_pass.authoritative_price,
            "promo_applied": bus_pass.promo_applied,
            "hmac_signature": bus_pass.hmac_signature,
            "status": bus_pass.status,
            "served_by_node": bus_pass.served_by_node,
            "created_at": bus_pass.created_at.isoformat(),
        },
        "cluster_status": {
            "active_replicas": dispatch["cluster_replicas"],
            "average_load_pct": dispatch["average_load_pct"],
        },
    }


@app.post("/api/passes/verify")
def verify_pass(payload: VerifyPassIn, db: Session = Depends(get_db)):
    """Anti-theft & anti-cloning verification gate."""
    bus_pass = db.query(BusPass).filter(BusPass.pass_code == payload.pass_code.strip()).first()
    if not bus_pass:
        raise HTTPException(status_code=404, detail="Bus pass not found (invalid pass code).")

    if bus_pass.status == "REVOKED":
        raise HTTPException(status_code=403, detail="Bus pass has been revoked.")

    if bus_pass.status == "USED" and bus_pass.pass_tier == "SINGLE":
        raise HTTPException(status_code=409, detail="Single-ride pass already used (cloned reuse blocked).")

    sig_valid = verify_pass_signature(
        pass_code=bus_pass.pass_code,
        passenger_email=bus_pass.passenger_email,
        route_code=bus_pass.route_code,
        pass_tier=bus_pass.pass_tier,
        price=bus_pass.authoritative_price,
        validation_nonce=bus_pass.validation_nonce,
        provided_signature=payload.hmac_signature.strip(),
    )
    if not sig_valid:
        raise HTTPException(
            status_code=403,
            detail="Anti-theft check failed: HMAC signature mismatch (forged or stolen pass).",
        )

    if payload.consume_ride and bus_pass.pass_tier == "SINGLE":
        bus_pass.status = "USED"
        db.commit()

    return {
        "valid": True,
        "pass_code": bus_pass.pass_code,
        "passenger_name": bus_pass.passenger_name,
        "route_code": bus_pass.route_code,
        "pass_tier": bus_pass.pass_tier,
        "authoritative_price": bus_pass.authoritative_price,
        "status": bus_pass.status,
    }


@app.get("/api/passes/recover")
def recover_passes(email: Optional[str] = None, pass_code: Optional[str] = None, db: Session = Depends(get_db)):
    """Anti-loss recovery: retrieve lost digital bus passes anytime from cloud storage."""
    if not email and not pass_code:
        rows = db.query(BusPass).order_by(BusPass.id.desc()).limit(25).all()
    elif pass_code:
        rows = db.query(BusPass).filter(BusPass.pass_code == pass_code.strip()).all()
    else:
        rows = (
            db.query(BusPass)
            .filter(BusPass.passenger_email == email.strip().lower())
            .order_by(BusPass.id.desc())
            .all()
        )
    return [
        {
            "pass_code": p.pass_code,
            "passenger_name": p.passenger_name,
            "passenger_email": p.passenger_email,
            "route_code": p.route_code,
            "pass_tier": p.pass_tier,
            "authoritative_price": p.authoritative_price,
            "hmac_signature": p.hmac_signature,
            "status": p.status,
            "served_by_node": p.served_by_node,
            "created_at": p.created_at.isoformat(),
        }
        for p in rows
    ]


@app.get("/api/cluster/status")
def cluster_status(db: Session = Depends(get_db)):
    snap = autoscaler.snapshot()
    db_events = db.query(ScalingEvent).order_by(ScalingEvent.id.desc()).limit(20).all()
    snap["persisted_scaling_events"] = [
        {
            "action": e.action,
            "previous_replicas": e.previous_replicas,
            "new_replicas": e.new_replicas,
            "load_pct": e.load_pct,
            "reason": e.reason,
            "created_at": e.created_at.isoformat(),
        }
        for e in db_events
    ]
    return snap


@app.post("/api/cluster/simulate-spike")
def simulate_traffic_spike(payload: TrafficSpikeIn, db: Session = Depends(get_db)):
    """Simulate a high-traffic booking burst and observe dynamic server provisioning."""
    served_nodes = {}
    scale_events = []
    for _ in range(payload.concurrent_requests):
        res = autoscaler.dispatch_request(load_increment=9.0)
        served_nodes[res["node_id"]] = served_nodes.get(res["node_id"], 0) + 1
        if res.get("scaled_event"):
            _record_scaling_event(db, res["scaled_event"])
            scale_events.append(res["scaled_event"])
    return {
        "requests_processed": payload.concurrent_requests,
        "distribution_by_node": served_nodes,
        "scaling_events_triggered": scale_events,
        "cluster_snapshot": autoscaler.snapshot(),
    }


@app.post("/api/cluster/cool-down")
def cool_down_cluster(db: Session = Depends(get_db)):
    ev = autoscaler.cool_down()
    _record_scaling_event(db, ev)
    return {"scaled_event": ev, "cluster_snapshot": autoscaler.snapshot()}
