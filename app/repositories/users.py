from __future__ import annotations

from typing import Any

from motor.motor_asyncio import AsyncIOMotorClientSession

from app.models.company import CompanyProfile
from app.models.user import User
from app.repositories import companies
from app.repositories.mongo import get_client, get_db

COLLECTION = "users"


def _from_doc(doc: dict[str, Any]) -> User:
    doc["id"] = doc.pop("_id")
    return User.model_validate(doc)


async def get_user_by_id(user_id: str) -> User | None:
    doc = await get_db()[COLLECTION].find_one({"_id": user_id})
    return _from_doc(doc) if doc else None


async def get_user_by_email(email: str) -> User | None:
    doc = await get_db()[COLLECTION].find_one({"email": email.strip().lower()})
    return _from_doc(doc) if doc else None


async def create_user(user: User, session: AsyncIOMotorClientSession | None = None) -> User:
    doc = user.model_dump()
    doc["_id"] = doc.pop("id")
    doc["email"] = doc["email"].strip().lower()
    if session is None:
        await get_db()[COLLECTION].insert_one(doc)
    else:
        await get_db()[COLLECTION].insert_one(doc, session=session)
    return user


async def create_company_with_admin(profile: CompanyProfile, admin: User) -> None:
    if profile.id != admin.company_id or admin.role != "admin":
        raise ValueError("company and its first admin must belong to the same tenant")
    # The unique index must exist before processing registration to protect concurrent signups.
    await ensure_user_indexes()
    # Materialize the collection before the transaction for a new installation.
    await get_db()[companies.COLLECTION].create_index("_id")
    async with await get_client().start_session() as session:
        async with session.start_transaction():
            await get_db()[companies.COLLECTION].insert_one(
                companies._to_doc(profile), session=session
            )
            await create_user(admin, session=session)


async def ensure_user_indexes() -> None:
    await get_db()[COLLECTION].create_index("email", unique=True)
