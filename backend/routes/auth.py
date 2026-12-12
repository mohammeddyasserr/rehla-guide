import json
import os
from typing import Literal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from services.auth import AuthenticatedUser, get_current_user, require_app_role
from services.rate_limit import auth_rate_limit


router = APIRouter(prefix="/auth", tags=["authentication"])


class SignupRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=128)


class AdminSignupRequest(SignupRequest):
    pass


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=128)


class AuthUserResponse(BaseModel):
    id: str
    name: str | None = None
    email: str | None = None
    role: Literal["user", "admin"]


class LoginResponse(BaseModel):
    access_token: str
    refresh_token: str | None = None
    expires_in: int | None = None
    expires_at: int | None = None
    token_type: str = "bearer"
    user: AuthUserResponse


class SignupResponse(BaseModel):
    user: AuthUserResponse


def _project_url() -> str:
    url = (os.getenv("SUPABASE_URL") or os.getenv("SUPABASE_PROJECT_URL") or "").rstrip("/")
    if not url:
        raise HTTPException(status_code=500, detail="SUPABASE_URL is not configured.")
    return url


def _service_key() -> str:
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    if not key:
        raise HTTPException(status_code=500, detail="SUPABASE_SERVICE_ROLE_KEY is not configured.")
    return key


def _public_key() -> str:
    key = os.getenv("SUPABASE_ANON_KEY") or os.getenv("SUPABASE_PUBLISHABLE_KEY")
    if not key:
        raise HTTPException(status_code=500, detail="SUPABASE_ANON_KEY is not configured.")
    return key


def _normalize_email(email: str) -> str:
    email = email.strip().lower()
    if email.count("@") != 1:
        raise HTTPException(status_code=422, detail="Invalid email address.")
    local, domain = email.rsplit("@", 1)
    if not local or "." not in domain:
        raise HTTPException(status_code=422, detail="Invalid email address.")
    return email


def _supabase_request(method: str, path: str, body: dict | None = None, service: bool = False) -> dict:
    url = f"{_project_url()}{path}"
    key = _service_key() if service else _public_key()
    headers = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = Request(url, data=data, headers=headers, method=method)

    try:
        with urlopen(request, timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"message": raw}
        message = payload.get("msg") or payload.get("message") or payload.get("error_description") or "Supabase Auth request failed."

        if exc.code == 409 or "already been registered" in str(message).lower():
            raise HTTPException(status_code=409, detail="An account with this email already exists.") from exc
        if exc.code in (400, 422):
            raise HTTPException(status_code=400, detail=message) from exc
        raise HTTPException(status_code=502, detail="Authentication service is unavailable.") from exc
    except URLError as exc:
        raise HTTPException(status_code=502, detail="Authentication service is unavailable.") from exc


def _create_supabase_user(name: str, email: str, password: str, role: Literal["user", "admin"]) -> dict:
    payload = _supabase_request(
        "POST",
        "/auth/v1/admin/users",
        {
            "email": email,
            "password": password,
            "email_confirm": True,
            "app_metadata": {"role": role, "name": name.strip()},
            "user_metadata": {"name": name.strip()},
        },
        service=True,
    )
    return payload


def _auth_user(user_data: dict, role: Literal["user", "admin"] | None = None) -> AuthUserResponse:
    app_metadata = user_data.get("app_metadata") or {}
    user_metadata = user_data.get("user_metadata") or {}
    resolved_role = role or app_metadata.get("role")
    if resolved_role not in ("user", "admin"):
        resolved_role = "user"
    return AuthUserResponse(
        id=str(user_data["id"]),
        name=app_metadata.get("name") or user_metadata.get("name"),
        email=user_data.get("email"),
        role=resolved_role,
    )


@router.post("/signup", response_model=SignupResponse, status_code=status.HTTP_201_CREATED)
def signup(
    payload: SignupRequest,
    _rate_limit: None = Depends(auth_rate_limit),
) -> SignupResponse:
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Name is required.")

    email = _normalize_email(payload.email)
    created = _create_supabase_user(name, email, payload.password, "user")
    return SignupResponse(user=_auth_user(created, role="user"))


@router.post("/login", response_model=LoginResponse)
def login(
    payload: LoginRequest,
    _rate_limit: None = Depends(auth_rate_limit),
) -> LoginResponse:
    email = _normalize_email(payload.email)
    session = _supabase_request(
        "POST",
        "/auth/v1/token?grant_type=password",
        {"email": email, "password": payload.password},
    )

    user_data = session.get("user") or {}
    app_metadata = user_data.get("app_metadata") or {}
    role = app_metadata.get("role")
    if role not in ("user", "admin"):
        raise HTTPException(status_code=403, detail="This account is not allowed to use the API.")

    return LoginResponse(
        access_token=session["access_token"],
        refresh_token=session.get("refresh_token"),
        expires_in=session.get("expires_in"),
        expires_at=session.get("expires_at"),
        token_type=session.get("token_type", "bearer"),
        user=_auth_user(user_data, role=role),
    )


@router.get("/me", response_model=AuthUserResponse)
def me(user: AuthenticatedUser = Depends(get_current_user)):
    claims = user.claims
    app_metadata = claims.get("app_metadata") or {}
    user_metadata = claims.get("user_metadata") or {}
    role = app_metadata.get("role")
    if role not in ("user", "admin"):
        raise HTTPException(status_code=403, detail="This account is not allowed to use the API.")
    return AuthUserResponse(
        id=str(user.user_id),
        name=app_metadata.get("name") or user_metadata.get("name"),
        email=claims.get("email"),
        role=role,
    )


require_admin = require_app_role("admin")


@router.post("/admin/users", response_model=SignupResponse, status_code=status.HTTP_201_CREATED)
def create_admin_user(
    payload: AdminSignupRequest,
    admin: AuthenticatedUser = Depends(require_admin),
) -> SignupResponse:
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Name is required.")

    email = _normalize_email(payload.email)
    created = _create_supabase_user(name, email, payload.password, "admin")
    return SignupResponse(user=_auth_user(created, role="admin"))
