"""Authoritative server pricing, anti-theft HMAC pass signing, and verification logic."""

import hashlib
import hmac
import os
from typing import Dict, Optional, Tuple
import uuid

from app.database import BusRoute


PASS_SIGNING_SECRET = os.getenv(
    "PASS_SIGNING_SECRET", "codealpha-buspass-hmac-secret-2026"
).encode("utf-8")

TIER_MULTIPLIERS: Dict[str, float] = {
    "SINGLE": 1.0,
    "DAILY": 2.2,
    "WEEKLY": 10.5,
    "MONTHLY_STUDENT": 28.0,
    "MONTHLY_REGULAR": 36.0,
}

PROMO_DISCOUNTS: Dict[str, float] = {
    "CLOUD10": 0.10,
    "STUDENT15": 0.15,
}


def compute_authoritative_price(
    route: BusRoute,
    pass_tier: str,
    promo_code: Optional[str] = None,
) -> Tuple[float, Optional[str]]:
    """
    Calculate the authoritative ticket price strictly on the server.
    Prevents incorrect pricing or client-side price tampering.
    """
    tier = pass_tier.upper().strip()
    if tier not in TIER_MULTIPLIERS:
        raise ValueError(f"Unsupported pass tier: {pass_tier}")

    base = route.base_fare * TIER_MULTIPLIERS[tier]
    applied_promo = None
    if promo_code:
        code = promo_code.upper().strip()
        if code in PROMO_DISCOUNTS:
            base = base * (1.0 - PROMO_DISCOUNTS[code])
            applied_promo = code

    return round(base, 2), applied_promo


def generate_pass_code() -> str:
    return f"CA-PASS-{uuid.uuid4().hex[:10].upper()}"


def sign_bus_pass(
    pass_code: str,
    passenger_email: str,
    route_code: str,
    pass_tier: str,
    price: float,
    validation_nonce: str,
) -> str:
    """Create an anti-theft, tamper-evident HMAC-SHA256 signature for the bus pass."""
    canonical = (
        f"{pass_code}|{passenger_email.lower().strip()}|{route_code.upper()}|"
        f"{pass_tier.upper()}|{price:.2f}|{validation_nonce}"
    )
    return hmac.new(PASS_SIGNING_SECRET, canonical.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_pass_signature(
    pass_code: str,
    passenger_email: str,
    route_code: str,
    pass_tier: str,
    price: float,
    validation_nonce: str,
    provided_signature: str,
) -> bool:
    expected = sign_bus_pass(
        pass_code=pass_code,
        passenger_email=passenger_email,
        route_code=route_code,
        pass_tier=pass_tier,
        price=price,
        validation_nonce=validation_nonce,
    )
    return hmac.compare_digest(expected, provided_signature or "")
