from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.context import current_tenant
from app.core.exceptions import NotFoundError
from app.core.security import decode_access_token
from app.core.settings import settings
from app.models.user import Role, User
from app.repositories.users import get_user_by_id

_bearer = HTTPBearer(auto_error=False)


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"})


async def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> AsyncIterator[User]:
    """Authenticate the Bearer token and bind the request to the token's company."""
    if creds is None or len(creds.credentials) > 4096:
        raise _unauthorized("Not authenticated")
    payload = decode_access_token(creds.credentials)
    if payload is None:
        raise _unauthorized("Invalid or expired token")
    user = await get_user_by_id(payload.sub)
    if user is None or user.company_id != payload.company_id:
        raise _unauthorized("Invalid or expired token")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Inactive account")
    token = current_tenant.set(user.company_id)
    try:
        yield user
    finally:
        current_tenant.reset(token)


def require_roles(*roles: Role, allow_demo: bool = False) -> Callable[..., Awaitable[User]]:
    async def guard(user: User = Depends(get_current_user)) -> User:
        if user.is_demo:
            if allow_demo:
                return user
        elif user.role in roles:
            return user
        raise HTTPException(status_code=403, detail="Insufficient permissions")

    return guard


require_admin = require_roles("admin")
require_member = require_roles("admin", "member")
# Runs that cost compute or write tenant data; the demo account (a viewer) may run them under quota.
require_writer = require_roles("admin", "member", allow_demo=True)


def can_manage_ingestion(user: User) -> bool:
    operators = {email.strip().lower() for email in settings.platform_operator_emails.split(",")}
    return user.role == "admin" and not user.is_demo and user.email.strip().lower() in operators


async def require_platform_operator(user: User = Depends(get_current_user)) -> User:
    if not can_manage_ingestion(user):
        raise HTTPException(status_code=403, detail="Platform operator permission required")
    return user


def ensure_own_company(company_id: str, user: User) -> None:
    # 404, not 403: other tenants' ids must not be confirmable.
    if company_id != user.company_id:
        raise NotFoundError("company not found")
