from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Cookie, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from models.sql.admin import Admin
from mydatabase import get_db
from schemas.admin import AdminLogin, AdminRegister
from utility import (
    create_admin_access_token,
    create_admin_refresh_token,
    hash_password,
    verify_password,
    verify_token,
    get_current_admin
)

admin_routes = APIRouter(
    prefix="/admin",
    tags=["Admin Route"],
)

REFRESH_COOKIE_NAME = "admin_refresh_token"
REFRESH_TOKEN_MAX_AGE = 60 * 60 * 24 * 7  # 7 days in seconds


@admin_routes.post("/register")
def register_admin(admin: AdminRegister, db: Session = Depends(get_db)):
    admin_exists = db.query(Admin).filter().first()

    if admin_exists:
        return {"message": "Admin already exists"}

    password_hash = hash_password(admin.password)

    new_admin = Admin(
        name=admin.name,
        phone_number=admin.phone_number,
        email=admin.email,
        password_hash=password_hash,
    )
    db.add(new_admin)
    db.commit()
    db.refresh(new_admin)
    return {"message": "Admin registered successfully", "admin_id": new_admin.id}


@admin_routes.post("/login")
def login_admin(
    admin: AdminLogin,
    response: Response,
    db: Session = Depends(get_db),
):
    admin_exists = db.query(Admin).filter(Admin.email == admin.email).first()

    if not admin_exists or not verify_password(admin.password, admin_exists.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    # Update last login time
    admin_exists.last_login = datetime.now(timezone.utc)
    db.commit()

    token_data = {
        "sub": admin_exists.email,
        "admin_id": str(admin_exists.id),
        "role": "admin",
    }
    access_token = create_admin_access_token(data=token_data)
    refresh_token = create_admin_refresh_token(data=token_data)

    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        httponly=True,
        max_age=REFRESH_TOKEN_MAX_AGE,
        expires=REFRESH_TOKEN_MAX_AGE,
        path="/",        # Matches /admin/refresh (use "/" if shared across broader paths)
        samesite="lax",       # Use "none" + secure=True if frontend & API are on different domains
        secure=False,         # Set to True in production (HTTPS)
    )

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "admin_id": admin_exists.id,
        "admin_name": admin_exists.name,
        "email": admin_exists.email,
    }


@admin_routes.post("/refresh")
def refresh_admin_token(
    admin_refresh_token: Optional[str] = Cookie(default=None),
    db: Session = Depends(get_db),
):
    print(admin_refresh_token)
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired admin refresh token",
    )

    if not admin_refresh_token:
        raise credentials_exception

    payload = verify_token(admin_refresh_token)
    email: Optional[str] = payload.get("sub")
    token_type: Optional[str] = payload.get("type")
    role: Optional[str] = payload.get("role")

    if not email or token_type != "refresh" or role != "admin":
        raise credentials_exception

    admin_user = db.query(Admin).filter(Admin.email == email).first()
    if not admin_user:
        raise credentials_exception

    new_access_token = create_admin_access_token(
        data={
            "sub": admin_user.email,
            "admin_id": str(admin_user.id),
            "role": "admin",
        }
    )

    return {
        "access_token": new_access_token,
        "token_type": "bearer",
    }

@admin_routes.get("/details")
def get_admin_details(current_admin: Admin = Depends(get_current_admin)):
    return {
        "id": current_admin.id,
        "name": current_admin.name,
        "email": current_admin.email,
        "phone_number": current_admin.phone_number,
        "last_login": current_admin.last_login,
    }


@admin_routes.post("/logout")
def logout_admin(response: Response):
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=False,  # Match your login cookie settings (True in production over HTTPS)
    )
    return {"message": "Admin logged out successfully"}