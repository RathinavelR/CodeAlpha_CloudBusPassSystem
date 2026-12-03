"""Database models and initial route catalog for the Cloud-Based Bus Pass System."""

import os
from datetime import datetime, timezone
from sqlalchemy import Column, DateTime, Float, Integer, String, Text, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./cloud_bus_passes.db")
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(DATABASE_URL, connect_args=connect_args, future=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, future=True)
Base = declarative_base()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class BusRoute(Base):
    __tablename__ = "bus_routes"

    id = Column(Integer, primary_key=True, index=True)
    route_code = Column(String(32), unique=True, nullable=False, index=True)
    origin = Column(String(128), nullable=False)
    destination = Column(String(128), nullable=False)
    distance_km = Column(Float, nullable=False)
    base_fare = Column(Float, nullable=False)


class BusPass(Base):
    __tablename__ = "bus_passes"

    id = Column(Integer, primary_key=True, index=True)
    pass_code = Column(String(40), unique=True, nullable=False, index=True)
    passenger_name = Column(String(128), nullable=False)
    passenger_email = Column(String(256), nullable=False, index=True)
    route_code = Column(String(32), nullable=False)
    pass_tier = Column(String(32), nullable=False)
    authoritative_price = Column(Float, nullable=False)
    promo_applied = Column(String(32), nullable=True)
    validation_nonce = Column(String(32), nullable=False)
    hmac_signature = Column(String(128), nullable=False)
    status = Column(String(24), nullable=False, default="ACTIVE")  # ACTIVE | USED | REVOKED
    served_by_node = Column(String(32), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


class ScalingEvent(Base):
    __tablename__ = "scaling_events"

    id = Column(Integer, primary_key=True, index=True)
    action = Column(String(32), nullable=False)  # SCALE_UP | SCALE_DOWN | FAILOVER
    previous_replicas = Column(Integer, nullable=False)
    new_replicas = Column(Integer, nullable=False)
    load_pct = Column(Float, nullable=False)
    reason = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


DEFAULT_ROUTES = [
    ("R101", "Central Station", "Tech Park Hub", 18.0, 25.0),
    ("R202", "Airport Terminal", "Downtown Metro", 28.0, 45.0),
    ("R303", "University Campus", "City Center", 12.0, 18.0),
    ("R404", "North Suburb", "Harbor Business District", 35.0, 55.0),
]


def init_db() -> None:
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        if db.query(BusRoute).count() == 0:
            for code, origin, dest, km, fare in DEFAULT_ROUTES:
                db.add(
                    BusRoute(
                        route_code=code,
                        origin=origin,
                        destination=dest,
                        distance_km=km,
                        base_fare=fare,
                    )
                )
            db.commit()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
