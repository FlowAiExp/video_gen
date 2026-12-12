"""Hardened Authentication, ToB/ToC Registration & Multi-Tenant RBAC Dependencies."""
from __future__ import annotations

import hmac
import os
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import (
    SESSION_COOKIE_NAME,
    check_rate_limit,
    create_access_token,
    hash_password,
    sanitize_text,
    validate_email,
    validate_password_strength,
    verify_access_token,
    verify_password,
)
from app.models.entities import AuditLog, Organization, PlatformConfig, Role, User, new_id, utc_now

router = APIRouter(prefix="/auth", tags=["auth"])

MODE_PERM_MAP = {
    "avatar": "studio.avatar",
    "anchor": "studio.avatar",
    "anchor_lean": "studio.avatar",
    "img2vid": "studio.img2vid",
    "replicate": "studio.video_replicate",
    "video_replicate": "studio.video_replicate",
    "clone": "studio.sofa_replicate",
    "sofa_replicate": "studio.sofa_replicate",
    "sofa_studio": "studio.sofa_studio",
    "drama": "studio.drama",
    "drama_commerce": "studio.drama",
    "ugc": "studio.ugc",
    "ugc_seeding": "studio.ugc",
}

TOKEN_TTL_SECONDS = 86400 * 7
MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 15


class LoginRequest(BaseModel):
    email: str
    password: str


class RegisterPersonalRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    email: str = Field(..., min_length=5, max_length=160)
    password: str = Field(..., min_length=8, max_length=128)
    phone: str = Field(default="", max_length=32)
    invite_code: str = Field(default="", max_length=64)


class RegisterEnterpriseRequest(BaseModel):
    company_name: str = Field(..., min_length=2, max_length=120)
    industry: str = Field(default="跨境电商 / 家居品牌", max_length=80)
    admin_name: str = Field(..., min_length=1, max_length=60)
    email: str = Field(..., min_length=5, max_length=160)
    password: str = Field(..., min_length=8, max_length=128)
    phone: str = Field(default="", max_length=32)
    invite_code: str = Field(default="", max_length=64)


def _get_registration_policy(db: Session) -> dict:
    """Load anti-abuse registration policy from PlatformConfig (editable live by super_admin)."""
    cfg = db.get(PlatformConfig, "registration_security")
    raw = cfg.value if (cfg and isinstance(cfg.value, dict)) else {}
    codes: list[str] = []
    for c in (raw.get("invite_codes") or []):
        if isinstance(c, str) and c.strip():
            codes.append(c.strip().upper())
        elif isinstance(c, dict) and c.get("enabled", True) and str(c.get("code") or "").strip():
            codes.append(str(c["code"]).strip().upper())
    env_codes = (os.environ.get("REGISTRATION_INVITE_CODES") or "").strip()
    if env_codes:
        for c in env_codes.split(","):
            if c.strip():
                codes.append(c.strip().upper())
    return {
        "require_invite_code": bool(raw.get("require_invite_code", True)),
        "invite_codes": list(dict.fromkeys(codes)),
        "personal_initial_credits": max(0, min(500, int(raw.get("personal_initial_credits", 20)))),
        "enterprise_initial_credits": max(0, min(5000, int(raw.get("enterprise_initial_credits", 50)))),
        "enterprise_require_approval": bool(raw.get("enterprise_require_approval", True)),
    }


def _verify_invite_code(db: Session, raw_code: str, ip: str, scope: str) -> tuple[dict, str]:
    policy = _get_registration_policy(db)
    code = (raw_code or "").strip().upper()
    if not policy["require_invite_code"]:
        return policy, code
    valid_codes = policy["invite_codes"]
    if not code:
        raise HTTPException(status_code=400, detail="当前为受邀注册制，请输入有效的邀请码")
    ok_inv, retry_inv = check_rate_limit("invite_try_ip", ip, max_requests=12, window_seconds=1800)
    if not ok_inv:
        raise HTTPException(status_code=429, detail=f"邀请码尝试次数过多，请 {retry_inv} 秒后重试")
    if not valid_codes or not any(hmac.compare_digest(code, v) for v in valid_codes):
        db.add(
            AuditLog(
                org_id=None,
                actor=f"ip:{ip}",
                module="安全告警",
                detail=f"{scope} 注册邀请码校验失败 (IP={ip})",
                meta={"ip": ip, "scope": scope},
                ok=False,
            )
        )
        db.commit()
        raise HTTPException(status_code=403, detail="邀请码无效或已过期，请联系平台顾问获取有效邀请码")
    return policy, code


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=8, max_length=128)


class LogoutRequest(BaseModel):
    all_devices: bool = False


def _client_ip(request: Request) -> str:
    # Trust Nginx's unconditionally set X-Real-IP first; never trust spoofable left-most X-Forwarded-For!
    xri = (request.headers.get("x-real-ip") or "").strip()
    if xri:
        return xri
    xff = (request.headers.get("x-forwarded-for") or "").strip()
    if xff:
        # Right-most entry is appended by our reverse proxy ($proxy_add_x_forwarded_for)
        return xff.split(",")[-1].strip() or "unknown"
    return request.client.host if request.client else "unknown"


def _is_https_request(request: Request) -> bool:
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "").lower()
    return proto == "https"


def _set_session_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=TOKEN_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=_is_https_request(request),
        path="/",
    )


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/", samesite="lax")


def _extract_raw_token(request: Request, authorization: str | None) -> str | None:
    if authorization and authorization.startswith("Bearer "):
        tok = authorization[7:].strip()
        if tok and tok.lower() not in {"null", "undefined"}:
            return tok
    cookie_tok = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_tok and cookie_tok.strip():
        return cookie_tok.strip()
    return None


def _issue_user_token(user: User) -> str:
    return create_access_token(
        {
            "sub": user.id,
            "role_id": user.role_id,
            "oid": user.org_id or "org_platform",
            "tv": int(user.token_version or 1),
        },
        ttl_seconds=TOKEN_TTL_SECONDS,
    )


def is_platform_admin(user: User, role: Role | None = None) -> bool:
    return bool((role and role.id == "super_admin") or user.role_id == "super_admin")


def is_org_admin(user: User, role: Role | None = None) -> bool:
    return bool((role and role.id == "org_admin") or user.role_id == "org_admin")


def resolve_page_session(request: Request, db: Session) -> tuple[User, Role | None] | None:
    """Best-effort server-side session verification for protected HTML/JS entry routes."""
    raw_tok = _extract_raw_token(request, request.headers.get("authorization"))
    if not raw_tok:
        return None
    payload = verify_access_token(raw_tok)
    if not payload or not payload.get("sub"):
        return None
    user = db.get(User, str(payload["sub"]))
    if not user or user.status != "active":
        return None
    if int(payload.get("tv") or 1) != int(user.token_version or 1):
        return None
    if user.org_id:
        org = db.get(Organization, user.org_id)
        if not org or org.status != "active":
            return None
    role = db.get(Role, user.role_id)
    return user, role


def can_access_org(
    user: User,
    role: Role | None,
    target_org_id: str | None,
    *,
    allow_shared: bool = False,
) -> bool:
    if is_platform_admin(user, role):
        return True
    if allow_shared and target_org_id is None:
        return True
    return bool(user.org_id and target_org_id == user.org_id)


def _user_dto(db: Session, user: User, role: Role | None) -> dict:
    org = db.get(Organization, user.org_id) if user.org_id else None
    org_type = org.org_type if org else "personal"
    is_plat = is_platform_admin(user, role)
    # Only enterprise-org admins get the enterprise portal; ToC personal spaces have no admin portal
    is_ent_admin = (not is_plat) and org_type == "enterprise" and is_org_admin(user, role)
    org_quota = int(org.monthly_quota_credits or 0) if org else 0
    org_used = int(org.used_credits or 0) if org else 0
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "phone": user.phone or "",
        "department": user.department,
        "role_id": user.role_id,
        "role_name": role.name if role else user.role_id,
        "permissions": list(role.permissions or []) if role else [],
        "monthly_quota_credits": int(user.monthly_quota_credits or 0),
        "used_credits": int(user.used_credits or 0),
        "remaining_credits": max(0, int(user.monthly_quota_credits or 0) - int(user.used_credits or 0)),
        "status": user.status,
        "org_id": user.org_id or "",
        "org_name": org.name if org else "个人工作空间",
        "org_type": org_type,
        "org_status": org.status if org else "active",
        "org_max_members": int(org.max_members or 1) if org else 1,
        "org_monthly_quota_credits": org_quota,
        "org_used_credits": org_used,
        "org_remaining_credits": max(0, org_quota - org_used),
        "is_platform_admin": is_plat,
        "is_org_admin": is_ent_admin,
        "can_access_admin": is_plat or is_ent_admin,
        "portal_url": "/admin" if is_plat else ("/enterprise" if is_ent_admin else None),
        "portal_short_label": "平台管理后台" if is_plat else ("企业管理后台" if is_ent_admin else None),
        "portal_full_label": "平台超级管理后台" if is_plat else ("进入企业管理后台" if is_ent_admin else None),
    }


def _resolve_user_from_token(db: Session, raw_token: str | None) -> tuple[User, Role | None] | None:
    if not raw_token:
        return None
    claims = verify_access_token(raw_token)
    if not claims or not claims.get("sub"):
        return None
    u = db.get(User, claims["sub"])
    if not u:
        return None
    if int(claims.get("tv") or 0) != int(u.token_version or 1):
        return None
    if u.status != "active":
        return None
    if u.org_id:
        org = db.get(Organization, u.org_id)
        if org and org.status != "active":
            return None
    return u, db.get(Role, u.role_id)


def get_optional_user(
    request: Request,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> tuple[User, Role | None] | None:
    """Used for media endpoints that support either session cookie/Bearer OR signed media token."""
    raw_token = _extract_raw_token(request, authorization)
    return _resolve_user_from_token(db, raw_token)


def get_current_user(
    request: Request,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> tuple[User, Role | None]:
    """Strictly enforced authentication via Bearer token or HttpOnly session cookie."""
    raw_token = _extract_raw_token(request, authorization)
    if not raw_token:
        raise HTTPException(status_code=401, detail="请先登录后再访问")
    claims = verify_access_token(raw_token)
    if not claims or not claims.get("sub"):
        raise HTTPException(status_code=401, detail="登录凭证无效或已过期，请重新登录")
    u = db.get(User, claims["sub"])
    if not u:
        raise HTTPException(status_code=401, detail="登录账号不存在，请重新登录")
    if int(claims.get("tv") or 0) != int(u.token_version or 1):
        raise HTTPException(status_code=401, detail="登录会话已失效（密码或权限已变更），请重新登录")
    if u.status != "active":
        raise HTTPException(status_code=403, detail="当前账号已被管理员禁用，请联系管理员启用")
    if u.org_id:
        org = db.get(Organization, u.org_id)
        if org and org.status != "active":
            msg = (
                "企业入驻申请正在审核中，审核通过后即可登录使用，请联系平台顾问加速开通"
                if org.status == "pending"
                else "所属企业/工作空间已暂停使用，请联系平台管理员"
            )
            raise HTTPException(status_code=403, detail=msg)
    return u, db.get(Role, u.role_id)


def require_platform_admin(
    ctx: tuple[User, Role | None] = Depends(get_current_user),
) -> tuple[User, Role | None]:
    user, role = ctx
    if not is_platform_admin(user, role):
        raise HTTPException(status_code=403, detail="仅平台超级管理员有权访问此系统配置")
    return user, role


def require_org_or_platform_admin(
    ctx: tuple[User, Role | None] = Depends(get_current_user),
) -> tuple[User, Role | None]:
    user, role = ctx
    if not (is_platform_admin(user, role) or is_org_admin(user, role)):
        raise HTTPException(status_code=403, detail="仅企业管理员或平台超级管理员可访问管理后台")
    return user, role


def enforce_studio_access(
    db: Session,
    *,
    mode: str,
    user: User,
    role: Role | None,
    batch_hooks: int = 1,
    credits_needed: int = 0,
) -> None:
    """Enforce live Admin Console module switches, RBAC permissions, org status & credit quota."""
    if user.status != "active":
        raise HTTPException(status_code=403, detail="当前账号已被管理员禁用，无法发起任务")

    org = db.get(Organization, user.org_id) if user.org_id else None
    if org and org.status != "active":
        raise HTTPException(status_code=403, detail="所属企业/工作空间已暂停使用，无法发起任务")

    cfg = db.get(PlatformConfig, "modules")
    modules = cfg.value if cfg and isinstance(cfg.value, list) else []
    mod_map = {m.get("id"): m.get("status") for m in modules if isinstance(m, dict)}
    norm = (
        "clone" if mode in {"clone", "sofa_replicate"}
        else ("replicate" if mode in {"replicate", "video_replicate"}
        else ("drama" if mode in {"drama", "drama_commerce"}
        else ("ugc" if mode in {"ugc", "ugc_seeding"}
        else ("avatar" if mode in {"anchor", "anchor_lean"} else mode))))
    )
    st = mod_map.get(norm, "live")
    perms = set(role.permissions or []) if role else set()
    is_admin_or_lead = bool(
        role and (role.id in {"super_admin", "org_admin", "ops_lead"} or any(p.startswith("admin.") for p in perms))
    )

    if st in {"coming", "hidden"}:
        raise HTTPException(status_code=403, detail=f"模块「{norm}」当前处于未开放状态，请联系平台管理员")
    if st == "beta" and not is_admin_or_lead:
        raise HTTPException(status_code=403, detail=f"模块「{norm}」当前仅对管理员/主管灰度开放")

    is_super = is_platform_admin(user, role)
    req_perm = MODE_PERM_MAP.get(mode)
    if req_perm and not is_super and req_perm not in perms:
        raise HTTPException(
            status_code=403,
            detail=f"当前角色「{role.name if role else user.role_id}」未开通该模块使用权限，请联系管理员调整",
        )

    if int(batch_hooks or 1) > 1:
        is_ugc_matrix = norm == "ugc" and int(batch_hooks or 1) <= 3
        batch_st = mod_map.get("batch", "live")
        if batch_st in {"coming", "hidden"} or (batch_st == "beta" and not is_admin_or_lead):
            raise HTTPException(status_code=403, detail="平台已关闭「批量裂变量产」功能")
        if not is_super and not is_ugc_matrix and "studio.batch" not in perms:
            raise HTTPException(status_code=403, detail="当前角色未开通「批量裂变量产」权限")

    if credits_needed > 0:
        # Row-level lock prevents concurrent double-spend race conditions on credit pools
        locked_user = db.scalars(select(User).where(User.id == user.id).with_for_update()).first() or user
        if locked_user.monthly_quota_credits > 0:
            remaining = max(0, int(locked_user.monthly_quota_credits) - int(locked_user.used_credits or 0))
            if credits_needed > remaining:
                raise HTTPException(
                    status_code=403,
                    detail=f"本月个人算力配额不足（本次需 {credits_needed} 点，剩余 {remaining} 点），请联系管理员调整配额",
                )

    if credits_needed > 0 and user.org_id:
        locked_org = db.scalars(select(Organization).where(Organization.id == user.org_id).with_for_update()).first()
        if locked_org and locked_org.org_type != "platform" and locked_org.monthly_quota_credits > 0:
            org_rem = max(0, int(locked_org.monthly_quota_credits) - int(locked_org.used_credits or 0))
            if credits_needed > org_rem:
                raise HTTPException(
                    status_code=403,
                    detail=f"所属企业算力池余量不足（本次需 {credits_needed} 点，企业剩余 {org_rem} 点），请联系平台扩容",
                )


@router.post("/login")
def login(body: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = _client_ip(request)
    email = (body.email or "").strip().lower()

    ok_ip, retry_ip = check_rate_limit("login_ip", ip, max_requests=25, window_seconds=300)
    if not ok_ip:
        raise HTTPException(status_code=429, detail=f"登录请求过于频繁，请 {retry_ip} 秒后重试")

    if email:
        ok_em, retry_em = check_rate_limit("login_email", email, max_requests=12, window_seconds=900)
        if not ok_em:
            raise HTTPException(status_code=429, detail=f"该账号尝试次数过多，请 {retry_em} 秒后重试")

    user = db.scalars(select(User).where(User.email == email)).first() if email else None
    now = utc_now()
    if user and user.locked_until and user.locked_until > now:
        wait_min = max(1, int((user.locked_until - now).total_seconds() // 60) + 1)
        raise HTTPException(
            status_code=429,
            detail=f"密码连续输错次数过多，账号已保护性锁定，请约 {wait_min} 分钟后重试",
        )

    if not user or not verify_password(body.password or "", user.password_hash):
        if user:
            fails = int(user.failed_login_attempts or 0) + 1
            if fails >= MAX_FAILED_LOGINS:
                user.failed_login_attempts = 0
                user.locked_until = now + timedelta(minutes=LOCKOUT_MINUTES)
                db.add(
                    AuditLog(
                        org_id=user.org_id,
                        actor=user.email,
                        module="安全告警",
                        detail=f"登录连续失败 {MAX_FAILED_LOGINS} 次，触发 {LOCKOUT_MINUTES} 分钟保护性锁定 (IP={ip})",
                        meta={"ip": ip, "email": user.email},
                        ok=False,
                    )
                )
            else:
                user.failed_login_attempts = fails
            db.commit()
        raise HTTPException(status_code=401, detail="邮箱或密码错误")

    if user.status != "active":
        raise HTTPException(status_code=403, detail="该账号已被管理员禁用，请联系所属企业或平台管理员")

    org = db.get(Organization, user.org_id) if user.org_id else None
    if org and org.status != "active":
        msg = (
            "企业入驻申请正在审核中，审核通过后即可登录使用，请联系平台顾问加速开通"
            if org.status == "pending"
            else "所属企业/工作空间已暂停使用，请联系平台管理员"
        )
        raise HTTPException(status_code=403, detail=msg)

    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_active_at = now
    db.commit()

    role = db.get(Role, user.role_id)
    token = _issue_user_token(user)
    _set_session_cookie(response, request, token)
    return {"access_token": token, "token_type": "bearer", "user": _user_dto(db, user, role)}


@router.post("/register-personal")
def register_personal(
    body: RegisterPersonalRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """ToC 个人创作者受邀自助注册：校验邀请码后创建独立私有空间并授予体验算力。"""
    ip = _client_ip(request)
    ok_ip, retry_ip = check_rate_limit("reg_ip", ip, max_requests=8, window_seconds=3600)
    if not ok_ip:
        raise HTTPException(status_code=429, detail=f"注册过于频繁，请 {retry_ip} 秒后重试")

    policy, used_code = _verify_invite_code(db, body.invite_code, ip, "ToC个人")

    email = body.email.strip().lower()
    if not validate_email(email):
        raise HTTPException(status_code=400, detail="请输入有效的邮箱地址")
    pwd_err = validate_password_strength(body.password)
    if pwd_err:
        raise HTTPException(status_code=400, detail=pwd_err)
    name = sanitize_text(body.name, 60)
    if len(name) < 1:
        raise HTTPException(status_code=400, detail="请输入您的昵称或姓名")
    phone = sanitize_text(body.phone, 32)

    if db.scalars(select(User).where(User.email == email)).first():
        raise HTTPException(status_code=409, detail="该邮箱已被注册，请直接登录或更换邮箱")

    init_credits = int(policy["personal_initial_credits"])
    org_id = new_id("org")
    user_id = new_id("usr")
    org = Organization(
        id=org_id,
        name=f"{name}的个人空间",
        slug=f"p-{uuid.uuid4().hex[:10]}",
        org_type="personal",
        industry="个人创作者 / 跨境电商",
        contact_name=name,
        contact_phone=phone,
        owner_user_id=user_id,
        monthly_quota_credits=init_credits,
        used_credits=0,
        max_members=1,
        status="active",
    )
    user = User(
        id=user_id,
        org_id=org_id,
        name=name,
        email=email,
        phone=phone,
        password_hash=hash_password(body.password),
        department="个人工作台",
        role_id="personal_creator",
        monthly_quota_credits=init_credits,
        used_credits=0,
        status="active",
        token_version=1,
        last_active_at=utc_now(),
    )
    db.add(org)
    db.flush()
    db.add(user)
    db.add(
        AuditLog(
            org_id=org_id,
            actor=name,
            module="租户注册",
            detail=f"ToC 个人受邀注册：{name} ({email}) · 初始配额 {init_credits} 点",
            meta={"ip": ip, "org_type": "personal", "invite_code_tail": used_code[-4:] if used_code else ""},
            ok=True,
        )
    )
    db.commit()

    role = db.get(Role, user.role_id)
    token = _issue_user_token(user)
    _set_session_cookie(response, request, token)
    return {"access_token": token, "token_type": "bearer", "user": _user_dto(db, user, role)}


@router.post("/register-enterprise")
def register_enterprise(
    body: RegisterEnterpriseRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """ToB 企业主体受邀入驻：校验邀请码，默认进入待审核队列防白嫖，审核通过后启用企业空间。"""
    ip = _client_ip(request)
    ok_ip, retry_ip = check_rate_limit("reg_ip", ip, max_requests=8, window_seconds=3600)
    if not ok_ip:
        raise HTTPException(status_code=429, detail=f"注册过于频繁，请 {retry_ip} 秒后重试")

    policy, used_code = _verify_invite_code(db, body.invite_code, ip, "ToB企业")

    email = body.email.strip().lower()
    if not validate_email(email):
        raise HTTPException(status_code=400, detail="请输入有效的企业管理员邮箱")
    pwd_err = validate_password_strength(body.password)
    if pwd_err:
        raise HTTPException(status_code=400, detail=pwd_err)
    company_name = sanitize_text(body.company_name, 120)
    admin_name = sanitize_text(body.admin_name, 60)
    industry = sanitize_text(body.industry or "跨境电商 / 品牌营销", 80)
    phone = sanitize_text(body.phone, 32)
    if len(company_name) < 2:
        raise HTTPException(status_code=400, detail="企业名称至少需要 2 个字符")
    if len(admin_name) < 1:
        raise HTTPException(status_code=400, detail="请输入企业管理员姓名")

    if db.scalars(select(User).where(User.email == email)).first():
        raise HTTPException(status_code=409, detail="该邮箱已被注册，请直接登录或更换企业邮箱")

    init_credits = int(policy["enterprise_initial_credits"])
    need_approval = bool(policy["enterprise_require_approval"])
    org_status = "pending" if need_approval else "active"

    org_id = new_id("org")
    user_id = new_id("usr")
    org = Organization(
        id=org_id,
        name=company_name,
        slug=f"ent-{uuid.uuid4().hex[:10]}",
        org_type="enterprise",
        industry=industry,
        contact_name=admin_name,
        contact_phone=phone,
        owner_user_id=user_id,
        monthly_quota_credits=init_credits,
        used_credits=0,
        max_members=20,
        status=org_status,
    )
    user = User(
        id=user_id,
        org_id=org_id,
        name=admin_name,
        email=email,
        phone=phone,
        password_hash=hash_password(body.password),
        department="企业管理中心",
        role_id="org_admin",
        monthly_quota_credits=init_credits,
        used_credits=0,
        status="active",
        token_version=1,
        last_active_at=utc_now(),
    )
    db.add(org)
    db.flush()
    db.add(user)
    db.add(
        AuditLog(
            org_id=org_id,
            actor=admin_name,
            module="租户注册",
            detail=(
                f"ToB 企业受邀提交入驻申请（待审核）：{company_name}（{admin_name} / {email}）"
                if need_approval
                else f"ToB 企业受邀入驻开通：{company_name}（{admin_name} / {email} · 试用 {init_credits} 点）"
            ),
            meta={"ip": ip, "org_type": "enterprise", "industry": industry, "pending": need_approval, "invite_code_tail": used_code[-4:] if used_code else ""},
            ok=True,
        )
    )
    db.commit()

    if need_approval:
        return {
            "pending_approval": True,
            "org_id": org_id,
            "org_name": company_name,
            "message": f"企业「{company_name}」入驻申请已提交！平台管理员审核通过后即可登录使用企业专属空间与配额。",
        }

    role = db.get(Role, user.role_id)
    token = _issue_user_token(user)
    _set_session_cookie(response, request, token)
    return {"access_token": token, "token_type": "bearer", "user": _user_dto(db, user, role)}


@router.post("/logout")
def logout(
    body: LogoutRequest | None = None,
    request: Request = None,
    response: Response = None,
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    if body and body.all_devices and request is not None:
        raw = _extract_raw_token(request, authorization)
        resolved = _resolve_user_from_token(db, raw)
        if resolved:
            u, _ = resolved
            u.token_version = int(u.token_version or 1) + 1
            db.commit()
    if response is not None:
        _clear_session_cookie(response)
    return {"ok": True}


@router.post("/change-password")
def change_password(
    body: ChangePasswordRequest,
    request: Request,
    response: Response,
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    if not verify_password(body.old_password, user.password_hash):
        raise HTTPException(status_code=400, detail="当前原密码输入不正确")
    if body.new_password == body.old_password:
        raise HTTPException(status_code=400, detail="新密码不能与原密码相同")
    pwd_err = validate_password_strength(body.new_password)
    if pwd_err:
        raise HTTPException(status_code=400, detail=pwd_err)

    user.password_hash = hash_password(body.new_password)
    user.token_version = int(user.token_version or 1) + 1
    db.add(
        AuditLog(
            org_id=user.org_id,
            actor=user.name,
            module="账号安全",
            detail=f"用户自助修改密码并吊销旧会话：{user.email}",
            ok=True,
        )
    )
    db.commit()

    new_token = _issue_user_token(user)
    _set_session_cookie(response, request, new_token)
    return {"ok": True, "access_token": new_token, "token_type": "bearer", "user": _user_dto(db, user, role)}


@router.get("/me")
def me(
    ctx: tuple[User, Role | None] = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user, role = ctx
    return _user_dto(db, user, role)
