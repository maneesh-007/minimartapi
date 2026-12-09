from fastapi import APIRouter,Response,Depends,HTTPException,status
from sqlalchemy.orm import Session
from fastapi import Depends
from schemas.admin import AdminRegister, AdminLogin 
from models.sql.admin import Admin
from mydatabase import get_db
from utility import create_refresh_token, hash_password,create_uuid,verify_password,create_admin_access_token,create_admin_refresh_token
from datetime import datetime, timezone

admin_routes = APIRouter(
    prefix="/admin",
    tags=["Admin Route"]
)

REFRESH_COOKIE_NAME = "admin_refresh_token"
REFRESH_TOKEN_MAX_AGE = 60 * 60 * 24 * 7  # 7 days in seconds

@admin_routes.post("/register")
def register_admin(admin:AdminRegister,db:Session = Depends(get_db)):

    admin_exists = db.query(Admin).filter().first()
    
    if admin_exists:
        return {"message": "Admin already exists"}  
    

    password_hash = hash_password(admin.password)

    id = create_uuid()

    new_admin = Admin(
        id=id,
        name=admin.name,
        phone_number=admin.phone_number,
        email=admin.email,
        password_hash=password_hash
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

    # Generate JWT tokens (using email as 'sub')
    access_token = create_admin_access_token(
    data={
        "sub": admin_exists.email,
        "admin_id": str(admin_exists.id),
        "role": "admin",
    }
)
    refresh_token = create_admin_refresh_token(
        data={
            "sub": admin_exists.email,
            "admin_id": str(admin_exists.id),
            "role": "admin",
        }
    )

    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        httponly=True,
        max_age=REFRESH_TOKEN_MAX_AGE,
        expires=REFRESH_TOKEN_MAX_AGE,
        path="/system/admin",  # Restricts cookie to admin routes (adjust if needed)
        samesite="lax",       # Use "none" + secure=True if frontend & API are on different domains
        secure=False,         # Set to True in production (HTTPS)
    )

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "admin_id": admin_exists.id,
        "admin_name": admin_exists.name,
        "email": admin_exists.email
    }