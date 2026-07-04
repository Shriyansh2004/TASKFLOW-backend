from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    validate_password_rules,
    verify_password,
)
from app.db.session import get_db
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.schemas.auth import LoginRequest, MessageResponse, SignupRequest, TokenResponse, UserSummary

router = APIRouter(prefix="/auth", tags=["auth"])
REFRESH_COOKIE_NAME = "taskflow_refresh_token"


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _set_refresh_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.secure_cookies,
        max_age=settings.refresh_token_expire_days * 24 * 60 * 60,
        domain=settings.cookie_domain,
        path="/",
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        domain=settings.cookie_domain,
        path="/",
    )


async def _issue_tokens(
    *,
    response: Response,
    session: AsyncSession,
    user: User,
    revoke_jti: str | None = None,
) -> TokenResponse:
    if revoke_jti:
        result = await session.execute(
            select(RefreshToken).where(RefreshToken.token_jti == revoke_jti)
        )
        existing = result.scalar_one_or_none()
        if existing and existing.revoked_at is None:
            existing.revoked_at = datetime.now(UTC)

    access_token, access_expires_at = create_access_token(str(user.id))
    refresh_token, refresh_expires_at, refresh_jti = create_refresh_token(str(user.id))
    session.add(
        RefreshToken(
            user_id=user.id,
            token_jti=refresh_jti,
            expires_at=refresh_expires_at,
        )
    )
    await session.commit()
    _set_refresh_cookie(response, refresh_token)
    return TokenResponse(
        access_token=access_token,
        access_token_expires_at=access_expires_at,
        user=UserSummary.model_validate(user),
    )


@router.post("/signup", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def signup(
    payload: SignupRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    validate_password_rules(payload.password)
    email = payload.email.lower()
    result = await db.execute(select(User).where(User.email == email))
    existing = result.scalar_one_or_none()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        )

    user = User(
        name=payload.name.strip(),
        email=email,
        password_hash=hash_password(payload.password),
    )
    db.add(user)
    await db.flush()
    return await _issue_tokens(response=response, session=db, user=user)


@router.post("/login", response_model=TokenResponse)
async def login(
    payload: LoginRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    result = await db.execute(select(User).where(User.email == payload.email.lower()))
    user = result.scalar_one_or_none()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    return await _issue_tokens(response=response, session=db, user=user)


@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    token = request.cookies.get(REFRESH_COOKIE_NAME)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token missing",
        )

    payload = decode_token(token, settings.refresh_token_audience, "refresh")
    result = await db.execute(
        select(RefreshToken).where(RefreshToken.token_jti == payload["jti"])
    )
    refresh_row = result.scalar_one_or_none()
    if (
        refresh_row is None
        or refresh_row.revoked_at is not None
        or _as_utc(refresh_row.expires_at) < datetime.now(UTC)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token is no longer valid",
        )

    result = await db.execute(select(User).where(User.id == UUID(payload["sub"])))
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
        )
    return await _issue_tokens(
        response=response,
        session=db,
        user=user,
        revoke_jti=payload["jti"],
    )


@router.post("/logout", response_model=MessageResponse)
async def logout(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> MessageResponse:
    token = request.cookies.get(REFRESH_COOKIE_NAME)
    if token:
        try:
            payload = decode_token(token, settings.refresh_token_audience, "refresh")
            result = await db.execute(
                select(RefreshToken).where(RefreshToken.token_jti == payload["jti"])
            )
            refresh_row = result.scalar_one_or_none()
            if refresh_row and refresh_row.revoked_at is None:
                refresh_row.revoked_at = datetime.now(UTC)
                await db.commit()
        except HTTPException:
            pass

    _clear_refresh_cookie(response)
    return MessageResponse(message="Logged out")


@router.get("/me", response_model=UserSummary)
async def me(current_user: User = Depends(get_current_user)) -> UserSummary:
    return UserSummary.model_validate(current_user)
