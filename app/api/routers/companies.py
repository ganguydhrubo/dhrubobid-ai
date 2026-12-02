from decimal import Decimal
from hmac import compare_digest
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from pymongo.errors import DuplicateKeyError

from app.api.deps import ensure_own_company, get_current_user, require_admin
from app.core.context import current_tenant
from app.core.rate_limit import enforce_actor_limit
from app.core.security import hash_password
from app.core.settings import settings
from app.models.company import CompanyProfile
from app.models.user import User, UserPublic
from app.repositories.audit import fire_and_forget
from app.repositories.companies import get_company, upsert_company
from app.repositories.users import create_company_with_admin, get_user_by_email

router = APIRouter(prefix="/companies", tags=["companies"])

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class CompanyProfileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str | None = Field(default=None, max_length=100)
    name: ShortText
    cpv_codes: list[ShortText] = Field(default_factory=list, max_length=100)
    regions: list[ShortText] = Field(default_factory=list, max_length=100)
    annual_turnover: Decimal = Field(default=Decimal("0"), ge=0, max_digits=22, decimal_places=2)
    turnover_currency: str = Field(default="EUR", pattern=r"^[A-Z]{3}$")
    capacity_tags: list[ShortText] = Field(default_factory=list, max_length=100)
    exclusion_flags: list[ShortText] = Field(default_factory=list, max_length=100)

    def to_profile(self, company_id: str | None = None) -> CompanyProfile:
        data = self.model_dump(exclude={"id"})
        if company_id is not None:
            data["id"] = company_id
        return CompanyProfile.model_validate(data)


class RegistrationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    company: CompanyProfileInput
    admin_email: str = Field(pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$", max_length=254)
    admin_password: str = Field(min_length=12, max_length=72, repr=False)

    @field_validator("admin_password")
    @classmethod
    def validate_password_bytes(cls, value: str) -> str:
        if len(value.encode()) > 72:
            raise ValueError("password must fit within 72 UTF-8 bytes")
        return value


class RegistrationResult(BaseModel):
    company: CompanyProfile
    admin: UserPublic


@router.post("/register", response_model=RegistrationResult, status_code=201)
async def register_company(
    data: RegistrationInput,
    registration_key: Annotated[
        str | None, Header(alias="X-Registration-Key", max_length=256)
    ] = None,
) -> RegistrationResult:
    """Provision a new tenant and first admin using the deployment operator's registration key."""
    secret = settings.company_registration_key
    if secret is None or len(secret.get_secret_value().encode()) < 32:
        raise HTTPException(status_code=404, detail="Company registration is not enabled")
    if not registration_key or not compare_digest(
        registration_key.encode(), secret.get_secret_value().encode()
    ):
        raise HTTPException(status_code=403, detail="Registration key is invalid")
    await enforce_actor_limit("registration", "platform", 6, 3600)
    if await get_user_by_email(data.admin_email) is not None:
        raise HTTPException(status_code=409, detail="Account already exists")
    profile = data.company.to_profile()
    admin = User(
        company_id=profile.id,
        email=data.admin_email.lower(),
        hashed_password=await run_in_threadpool(hash_password, data.admin_password),
        role="admin",
    )
    try:
        await create_company_with_admin(profile, admin)
    except DuplicateKeyError as exc:
        raise HTTPException(status_code=409, detail="Account already exists") from exc
    current_tenant.set(profile.id)
    fire_and_forget("company.register", {"id": profile.id, "admin_id": admin.id})
    return RegistrationResult(company=profile, admin=UserPublic.from_user(admin))


@router.post("", response_model=CompanyProfile, status_code=201)
@router.put("/me", response_model=CompanyProfile)
async def save_company_profile(
    profile: CompanyProfileInput,
    user: User = Depends(require_admin),
) -> CompanyProfile:
    """Create or replace the calling admin's company profile."""
    result = await upsert_company(profile.to_profile(user.company_id))
    fire_and_forget("company.upsert", {"id": result.id})
    return result


@router.get("/me", response_model=CompanyProfile)
async def read_own_company(user: User = Depends(get_current_user)) -> CompanyProfile:
    return await get_company(user.company_id)


@router.get("/{company_id}", response_model=CompanyProfile)
async def read_company(
    company_id: str,
    user: User = Depends(get_current_user),
) -> CompanyProfile:
    ensure_own_company(company_id, user)
    return await get_company(company_id)
