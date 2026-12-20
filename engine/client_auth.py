"""
Client Authentication & Authorization Domain Service for Algorise AI Solutions.
Handles PIN hashing, credential verification, and admin key validation.
"""

import hashlib
import hmac
from typing import Optional
from fastapi import HTTPException


def hash_pin(pin: str) -> str:
    """Computes SHA-256 hash of a 4-digit PIN."""
    return hashlib.sha256(pin.encode("utf-8")).hexdigest()


def verify_pin(stored_hash: Optional[str], provided_pin: Optional[str]) -> bool:
    """Verifies whether provided PIN matches the stored hash (fail-closed)."""
    if not stored_hash or not provided_pin:
        return False
    candidate = hash_pin(str(provided_pin).strip())
    return hmac.compare_digest(str(stored_hash), candidate)


def verify_client_pin(
    client_pin_hash: Optional[str],
    provided_pin: Optional[str],
    is_production: bool = False,
) -> None:
    """
    Enforces client PIN verification across all environments (fail-closed).
    Raises HTTPException(401) when PIN hash is missing or PIN does not match.
    """
    if not client_pin_hash:
        raise HTTPException(
            status_code=401,
            detail="Unauthorized: Client PIN is not configured",
        )

    if not verify_pin(client_pin_hash, provided_pin):
        detail_msg = (
            "Unauthorized: Valid 4-digit PIN required"
            if is_production
            else "Invalid or missing 4-digit PIN"
        )
        raise HTTPException(status_code=401, detail=detail_msg)


def verify_admin_key(
    provided_key: Optional[str],
    expected_secret: str,
) -> None:
    """
    Owner/Admin endpoint gatekeeper.
    Raises HTTPException(403) if the admin secret is incorrect or missing.
    """
    if not provided_key or provided_key != expected_secret:
        raise HTTPException(
            status_code=403,
            detail="Unauthorized: Invalid admin secret key",
        )
