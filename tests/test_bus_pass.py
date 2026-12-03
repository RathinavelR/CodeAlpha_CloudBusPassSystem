"""Automated tests for Task 3: Cloud-Based Bus Pass System."""

from concurrent.futures import ThreadPoolExecutor
import os
import tempfile

import pytest
from fastapi.testclient import TestClient

_tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp.close()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp.name}"

from app.autoscaler import autoscaler  # noqa: E402
from app.database import Base, engine, init_db  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(autouse=True)
def clean_state():
    Base.metadata.drop_all(bind=engine)
    init_db()
    # Reset autoscaler to baseline
    autoscaler.nodes.clear()
    autoscaler.recent_events.clear()
    autoscaler._next_id = 1
    autoscaler._ensure_min_replicas()
    yield


def test_authoritative_pricing_blocks_tampering():
    with TestClient(app) as client:
        # Forged client price must be rejected
        tampered = client.post(
            "/api/passes/book",
            json={
                "passenger_name": "Rohan Verma",
                "passenger_email": "rohan@student.edu",
                "route_code": "R101",
                "pass_tier": "MONTHLY_STUDENT",
                "client_quoted_price": 5.0,
            },
        )
        assert tampered.status_code == 400
        assert "Incorrect pricing rejected" in tampered.json()["detail"]

        # Valid server-priced booking with promo STUDENT15: 25 * 28 * 0.85 = 595.0
        ok = client.post(
            "/api/passes/book",
            json={
                "passenger_name": "Rohan Verma",
                "passenger_email": "rohan@student.edu",
                "route_code": "R101",
                "pass_tier": "MONTHLY_STUDENT",
                "promo_code": "STUDENT15",
            },
        )
        assert ok.status_code == 200
        p = ok.json()["pass"]
        assert p["authoritative_price"] == 595.0
        assert p["promo_applied"] == "STUDENT15"


def test_anti_theft_verification_and_anti_loss_recovery():
    with TestClient(app) as client:
        booked = client.post(
            "/api/passes/book",
            json={
                "passenger_name": "Meera Iyer",
                "passenger_email": "meera@cloud.org",
                "route_code": "R202",
                "pass_tier": "SINGLE",
            },
        ).json()["pass"]

        # Tampered HMAC signature must fail
        forged = client.post(
            "/api/passes/verify",
            json={"pass_code": booked["pass_code"], "hmac_signature": "0" * 64},
        )
        assert forged.status_code == 403

        # Valid verification + single-ride consumption
        first_use = client.post(
            "/api/passes/verify",
            json={
                "pass_code": booked["pass_code"],
                "hmac_signature": booked["hmac_signature"],
                "consume_ride": True,
            },
        )
        assert first_use.status_code == 200
        assert first_use.json()["status"] == "USED"

        # Re-using cloned single-ride pass is blocked
        replay = client.post(
            "/api/passes/verify",
            json={
                "pass_code": booked["pass_code"],
                "hmac_signature": booked["hmac_signature"],
                "consume_ride": True,
            },
        )
        assert replay.status_code == 409

        # Anti-loss recovery by email returns the pass
        recovered = client.get("/api/passes/recover", params={"email": "meera@cloud.org"})
        assert recovered.status_code == 200
        assert len(recovered.json()) == 1
        assert recovered.json()[0]["pass_code"] == booked["pass_code"]


def test_dynamic_server_autoscaling_and_concurrency():
    with TestClient(app) as client:
        spike = client.post("/api/cluster/simulate-spike", json={"concurrent_requests": 30})
        assert spike.status_code == 200
        snap = spike.json()["cluster_snapshot"]
        assert snap["active_healthy_replicas"] > snap["min_replicas"]
        assert len(spike.json()["scaling_events_triggered"]) >= 1

        # Concurrent bookings should all succeed with unique pass codes
        def book_one(idx: int):
            return client.post(
                "/api/passes/book",
                json={
                    "passenger_name": f"User {idx}",
                    "passenger_email": f"user{idx}@bus.cloud",
                    "route_code": "R303",
                    "pass_tier": "DAILY",
                },
            )

        with ThreadPoolExecutor(max_workers=6) as pool:
            responses = list(pool.map(book_one, range(12)))

        assert all(r.status_code == 200 for r in responses)
        codes = {r.json()["pass"]["pass_code"] for r in responses}
        assert len(codes) == 12
