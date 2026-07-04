from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import HTTPException, status

from app.core.config import settings

password_hasher = PasswordHasher()


def validate_password_rules(password: str) -> None:
    rules = [
        (len(password) >= settings.password_min_length, "at least 8 characters"),
        (re.search(r"[A-Z]", password) is not None, "one uppercase letter"),
        (re.search(r"[a-z]", password) is not None, "one lowercase letter"),
        (re.search(r"\d", password) is not None, "one number"),
    ]
    unmet = [rule for passed, rule in rules if not passed]
    if unmet:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "Password must contain "
                + ", ".join(unmet[:-1])
                + (" and " if len(unmet) > 1 else "")
                + unmet[-1]
            )
            if len(unmet) > 1
            else f"Password must contain {unmet[0]}",
        )


def hash_password(password: str) -> str:
    return password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return password_hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False


def _build_token(
    *,
    user_id: str,
    audience: str,
    expires_delta: timedelta,
    token_type: str,
    jti: str | None = None,
) -> tuple[str, datetime, str]:
    expires_at = datetime.now(UTC) + expires_delta
    token_jti = jti or str(uuid4())
    payload = {
        "sub": user_id,
        "aud": audience,
        "type": token_type,
        "jti": token_jti,
        "exp": expires_at,
        "iat": datetime.now(UTC),
    }
    token = jwt.encode(payload, settings.secret_key, algorithm="HS256")
    return token, expires_at, token_jti


def create_access_token(user_id: str) -> tuple[str, datetime]:
    token, expires_at, _ = _build_token(
        user_id=user_id,
        audience=settings.access_token_audience,
        expires_delta=timedelta(minutes=settings.access_token_expire_minutes),
        token_type="access",
    )
    return token, expires_at


def create_refresh_token(user_id: str) -> tuple[str, datetime, str]:
    return _build_token(
        user_id=user_id,
        audience=settings.refresh_token_audience,
        expires_delta=timedelta(days=settings.refresh_token_expire_days),
        token_type="refresh",
    )


def decode_token(token: str, audience: str, expected_type: str) -> dict:
    try:
        payload = jwt.decode(
            token,
            settings.secret_key,
            algorithms=["HS256"],
            audience=audience,
        )
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token expired") from exc
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token") from exc

    if payload.get("type") != expected_type:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token type",
        )
    return payload
