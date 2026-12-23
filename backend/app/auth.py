from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
from typing import Any, Dict, Optional

from fastapi import HTTPException, Request, status

APP_NAME = "Rakshak-108"

_DEFAULT_EMAIL = "commander@gmail.com"
_DEFAULT_PASS = "commander123"
_TOKEN_TTL_SECONDS = 60 * 60 * 24  # 24 hours


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


def _get_auth_secret() -> bytes:
    raw = os.getenv("AUTH_SECRET", "").strip()
    if raw:
        return raw.encode("utf-8")
    seed = os.getenv("DATABASE_URL", "") or os.getenv("GROQ_API_KEY", "") or "rakshak108-vsp-vzm-2026"
    return hashlib.sha256(f"rakshak108::{seed}".encode("utf-8")).digest()


def _commander_config() -> Dict[str, Any]:
    email = os.getenv("COMMANDER_EMAIL", _DEFAULT_EMAIL).strip().lower()
    password = os.getenv("COMMANDER_PASSWORD", _DEFAULT_PASS)
    name = os.getenv("COMMANDER_NAME", "Commander-01").strip() or "Commander-01"
    salt = hashlib.sha256(f"rakshak-salt::{email}".encode("utf-8")).digest()
    pw_hash = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100_000)
    return {"email": email, "name": name, "salt": salt, "pw_hash": pw_hash}


def verify_commander_credentials(email: str, password: str) -> Optional[Dict[str, str]]:
    """Verify commander email & password using PBKDF2 + constant-time comparison."""
    cfg = _commander_config()
    norm_email = (email or "").strip().lower()
    candidate_hash = hashlib.pbkdf2_hmac(
        "sha256", (password or "").encode("utf-8"), cfg["salt"], 100_000
    )
    email_ok = hmac.compare_digest(norm_email.encode("utf-8"), cfg["email"].encode("utf-8"))
    pw_ok = hmac.compare_digest(candidate_hash, cfg["pw_hash"])
    if not (email_ok and pw_ok):
        return None
    return {"email": cfg["email"], "name": cfg["name"], "role": "COMMANDER"}


def create_access_token(user: Dict[str, str]) -> str:
    """Create a signed HMAC-SHA256 bearer token for an authenticated commander."""
    now = int(time.time())
    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    payload = _b64url_encode(
        json.dumps(
            {
                "sub": user["email"],
                "name": user["name"],
                "role": user["role"],
                "iat": now,
                "exp": now + _TOKEN_TTL_SECONDS,
            },
            separators=(",", ":"),
        ).encode("utf-8")
    )
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = hmac.new(_get_auth_secret(), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64url_encode(sig)}"


def decode_access_token(token: Optional[str]) -> Optional[Dict[str, Any]]:
    """Validate token signature and expiration; returns claims or None."""
    if not token or "." not in token:
        return None
    parts = token.strip().split(".")
    if len(parts) != 3:
        return None
    header_b64, payload_b64, sig_b64 = parts
    try:
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = hmac.new(_get_auth_secret(), signing_input, hashlib.sha256).digest()
        actual_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, actual_sig):
            return None
        claims = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        if int(claims.get("exp", 0)) < int(time.time()):
            return None
        if claims.get("role") != "COMMANDER":
            return None
        return claims
    except Exception:
        return None


def _extract_bearer(request: Request, allow_query_token: bool = False) -> Optional[str]:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    if allow_query_token:
        qt = request.query_params.get("token", "").strip()
        if qt:
            return qt
    return None


def require_commander(request: Request) -> Dict[str, Any]:
    token = _extract_bearer(request, allow_query_token=False)
    claims = decode_access_token(token)
    if not claims:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Commander authentication required. Please sign in.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return claims


def require_commander_or_query(request: Request) -> Dict[str, Any]:
    token = _extract_bearer(request, allow_query_token=True)
    claims = decode_access_token(token)
    if not claims:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Commander authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return claims


def optional_commander(request: Request) -> Optional[Dict[str, Any]]:
    token = _extract_bearer(request, allow_query_token=False)
    return decode_access_token(token)
