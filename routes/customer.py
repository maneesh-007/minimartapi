from fastapi import APIRouter, Depends, HTTPException, status,Cookie,Response
from pydantic import BaseModel
from typing import Optional
from sqlalchemy.orm import Session

from utility import (
    hash_password,
    create_uuid,
    verify_password,
    get_current_customer,
    create_access_token,
    create_refresh_token,
    verify_token,
    get_current_admin
)
from schemas.customer import RegisterCustomer, LoginCusstomer
from mydatabase import get_db
from sqlalchemy import func
from models.sql.customer import Customer
from models.sql.admin import Admin

class RefreshTokenRequest(BaseModel):
    refresh_token: str

customer_routes = APIRouter(
    prefix="/customer",
    tags=["Customer"]
)

@customer_routes.post("/generate_hash")
def generate_hash(plain_text:str):

    return hash_password(plain_text)

@customer_routes.post("/verify-hash")
def check_hash(plain_text:str,hash_text:str):

    if verify_password(plain_text,hash_text) :
        return{"message":"Hash Match"}

    return {"message":"Hash Dont Match"}




@customer_routes.post("/register", status_code=status.HTTP_201_CREATED)
def register_customer(customer: RegisterCustomer, db: Session = Depends(get_db)):
    # 1. Check if the email already exists
    usercheck = db.query(Customer).filter(Customer.email == customer.email).first()
    if usercheck:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, 
            detail="Email already taken"
        )
    
    # 2. Hash the password
    password_hashed = hash_password(customer.password)
    id = create_uuid()

    try:
        new_customer = Customer(
            id=create_uuid(),
            first_name=customer.first_name,
            last_name=customer.last_name,
            phone_number=customer.phone,
            email=customer.email,
            password_hash=password_hashed
        )

        db.add(new_customer)
        db.commit()
        db.refresh(new_customer)

        return {"message": "Customer added successfully"}

    except Exception as e:
        db.rollback()  # Rollback the session to prevent it from staying in a broken state
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred while creating the customer."
        )


@customer_routes.post("/login")
def login_customer(
    user: LoginCusstomer,
    response: Response,
    db: Session = Depends(get_db),
):
    customer = db.query(Customer).filter(Customer.email == user.email).first()

    if not customer or not verify_password(user.password, customer.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid email or password",
        )

    access_token = create_access_token(data={"sub": customer.email, "role": "customer"})
    refresh_token = create_refresh_token(data={"sub": customer.email, "role": "customer"})

    response.set_cookie(
        key="refresh_token",
        value=refresh_token,
        httponly=True,
        samesite="lax",
        secure=False,  # Required by browsers when samesite="none"
        path="/",
        max_age=7 * 24 * 60 * 60,
    )

    return {
        "access_token": access_token,
        "token_type": "bearer",
    }

@customer_routes.post("/refresh")
def refresh_access_token(
    refresh_token: Optional[str] = Cookie(default=None),
    db: Session = Depends(get_db),
):
    print(refresh_token)
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired refresh token",
    )

    if not refresh_token:
        raise credentials_exception

    payload = verify_token(refresh_token)
    email: Optional[str] = payload.get("sub")
    token_type: Optional[str] = payload.get("type")
    role: Optional[str] = payload.get("role")

    if not email or token_type != "refresh" or (role and role != "customer"):
        raise credentials_exception

    customer = db.query(Customer).filter(Customer.email == email).first()
    if not customer:
        raise credentials_exception

    new_access_token = create_access_token(
        data={"sub": customer.email, "role": "customer"}
    )
    return {"access_token": new_access_token, "token_type": "bearer"}

@customer_routes.get("/me")
def get_logged_in_customer(current_customer: Customer = Depends(get_current_customer)):
    return {
        "id": current_customer.id,
        "email": current_customer.email,
        "first_name": current_customer.first_name,
        "last_name": current_customer.last_name
    }

@customer_routes.post("/logout")
def logout_customer(response: Response):
    response.delete_cookie(
        key="refresh_token",
        path="/",
        httponly=True,
        samesite="lax",
        secure=False,  # Required by browsers when samesite="none",  # Match your login cookie setting (True in production over HTTPS)
    )
    return {"message": "Logged out successfully"}


@customer_routes.get("/count")
def get_total_customers(
    db: Session = Depends(get_db),
    admin : Admin = Depends(get_current_admin)
    
):
    total = db.query(func.count(Customer.id)).scalar()
    return {"total_customers": total}