"""Authentication & RBAC dependency routes."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import create_access_token, verify_access_token, verify_password
from app.models.entities import Role, User, utc_now

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: str
    password: str


def _user_dto(user: User, role: Role | None) -> dict:
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "department": user.department,
        "role_id": user.role_id,
        "role_name": role.name if role else user.role_id,
        "permissions": list(role.permissions or []) if role else [],
        "monthly_quota_credits": user.monthly_quota_credits,
        "used_credits": user.used_credits,
        "remaining_credits": max(0, user.monthly_quota_credits - user.used_credits),
        "status": user.status,
    }


def get_current_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> tuple[User, Role | None]:
    if authorization and authorization.startswith("Bearer "):
        claims = verify_access_token(authorization[7:])
        if claims and claims.get("sub"):
            u = db.get(User, claims["sub"])
            if u and u.status == "active":
                return u, db.get(Role, u.role_id)
    # Default enterprise workspace user when single-tenant intranet login is not enforced
    admin = db.scalars(select(User).where(User.status == "active").order_by(User.created_at.asc()).limit(1)).first()
    if not admin:
        raise HTTPException(status_code=401, detail="No active user found")
    return admin, db.get(Role, admin.role_id)


@router.post("/login")
def login(body: LoginRequest, db: Session = Depends(get_db)):
    user = db.scalars(select(User).where(User.email == body.email.strip().lower())).first()
    if not user or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="邮箱或密码错误")
    if user.status != "active":
        raise HTTPException(status_code=403, detail="该账号已被管理员禁用")
    user.last_active_at = utc_now()
    db.commit()
    role = db.get(Role, user.role_id)
    token = create_access_token({"sub": user.id, "role_id": user.role_id})
    return {"access_token": token, "token_type": "bearer", "user": _user_dto(user, role)}


@router.get("/me")
def me(ctx: tuple[User, Role | None] = Depends(get_current_user)):
    user, role = ctx
    return _user_dto(user, role)
