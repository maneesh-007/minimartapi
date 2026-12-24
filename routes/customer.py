from fastapi import APIRouter, Depends, HTTPException, status,Cookie,Response
from pydantic import BaseModel
from typing import Optional,List
from sqlalchemy.orm import Session
from datetime import datetime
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
from models.nosql.product import Product
from sqlalchemy import func
from models.sql.customer import Customer
from models.sql.admin import Admin
from models.sql.payment import Payment
from models.sql.transaction import Transaction

from beanie import PydanticObjectId
from bson.errors import InvalidId
from fastapi import Path
from datetime import datetime, timezone
from notifications.sse_manager import admin_notification_broker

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


from fastapi import Query
from pydantic import Field
from sqlalchemy import outerjoin

class OrderItemResponse(BaseModel):
    productId: int | str
    quantity: int


class OrderShippingResponse(BaseModel):
    fullName: Optional[str] = ""
    phone: Optional[str] = ""
    addressLine1: Optional[str] = ""
    addressLine2: Optional[str] = ""
    city: Optional[str] = ""
    state: Optional[str] = ""
    postalCode: Optional[str] = ""


class CustomerOrderResponse(BaseModel):
    order_id: str
    transaction_id: str
    payment_id: str
    gateway_payment_id: Optional[str] = None
    status: str
    transaction_status: Optional[str] = None
    amount: float
    amount_paise: int
    currency: str = "INR"
    created_at: datetime
    shipping: Optional[OrderShippingResponse] = None
    items: List[OrderItemResponse] = Field(default_factory=list)


class CustomerOrdersListResponse(BaseModel):
    orders: List[CustomerOrderResponse]
    total: int
    limit: int
    offset: int


@customer_routes.get("/my-orders", response_model=CustomerOrdersListResponse)
def get_my_orders(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
):
    query = (
        db.query(Payment, Transaction)
        .outerjoin(
            Transaction,
            (Payment.transaction_id == Transaction.id)
            & (Transaction.customer_id == current_customer.id),
        )
        .filter(Payment.customer_id == current_customer.id)
    )

    if status_filter:
        normalized = status_filter.strip().upper()
        if normalized == "SUCCESS":
            normalized = "COMPLETED"
        query = query.filter(Payment.status == normalized)

    total = query.count()
    rows = (
        query.order_by(Payment.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    orders: List[CustomerOrderResponse] = []
    for payment, transaction in rows:
        details = payment.order_details if isinstance(payment.order_details, dict) else {}
        raw_items = details.get("items") if isinstance(details.get("items"), list) else []

        items = [
            OrderItemResponse(
                productId=item.get("productId", ""),
                quantity=int(item.get("quantity", 1)),
            )
            for item in raw_items
            if isinstance(item, dict)
        ]

        shipping = OrderShippingResponse(
            fullName=details.get("fullName", ""),
            phone=details.get("phone", ""),
            addressLine1=details.get("addressLine1", ""),
            addressLine2=details.get("addressLine2", ""),
            city=details.get("city", ""),
            state=details.get("state", ""),
            postalCode=details.get("postalCode", ""),
        )

        amount_inr = float(payment.amount or 0)
        orders.append(
            CustomerOrderResponse(
                order_id=payment.transaction_id or payment.id,
                transaction_id=payment.transaction_id,
                payment_id=payment.id,
                gateway_payment_id=payment.gateway_payment_id,
                status=payment.status,
                transaction_status=transaction.status if transaction else None,
                amount=amount_inr,
                amount_paise=round(amount_inr * 100),
                currency=payment.currency or "INR",
                created_at=payment.created_at,
                shipping=shipping,
                items=items,
            )
        )

    return CustomerOrdersListResponse(
        orders=orders,
        total=total,
        limit=limit,
        offset=offset,
    )

class OrderItemDetailResponse(BaseModel):
    productId: str
    quantity: int
    name: Optional[str] = None
    image: Optional[str] = None
    category: Optional[str] = None
    price: Optional[float] = None
    line_total: Optional[float] = None
    is_available: bool = False


class CustomerOrderDetailResponse(CustomerOrderResponse):
    items: List[OrderItemDetailResponse] = Field(default_factory=list)
    total_products: int = 0
    total_quantity: int = 0
    subtotal: float = 0.0
    delivery_fee: float = 0.0


async def _hydrate_order_items(raw_items: list) -> tuple[List[OrderItemDetailResponse], float, int]:
    hydrated: List[OrderItemDetailResponse] = []
    subtotal = 0.0
    total_quantity = 0

    for raw in raw_items:
        if not isinstance(raw, dict):
            continue

        pid_str = str(raw.get("productId", "")).strip()
        qty = max(0, int(raw.get("quantity", 1) or 0))
        total_quantity += qty

        product = None
        if pid_str:
            try:
                product = await Product.get(PydanticObjectId(pid_str))
            except (ValueError, InvalidId):
                product = None

        if product is not None:
            unit_price = float(product.price or 0)
            line_total = round(unit_price * qty, 2)
            subtotal += line_total
            hydrated.append(
                OrderItemDetailResponse(
                    productId=pid_str,
                    quantity=qty,
                    name=product.name,
                    image=product.image or "",
                    category=product.category or "",
                    price=unit_price,
                    line_total=line_total,
                    is_available=True,
                )
            )
        else:
            hydrated.append(
                OrderItemDetailResponse(
                    productId=pid_str,
                    quantity=qty,
                    is_available=False,
                )
            )

    return hydrated, round(subtotal, 2), total_quantity


@customer_routes.get(
    "/my-orders/{order_id}",
    response_model=CustomerOrderDetailResponse,
)
async def get_my_order_details(
    order_id: str = Path(..., min_length=1),
    current_customer: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
):
    row = (
        db.query(Payment, Transaction)
        .outerjoin(
            Transaction,
            (Payment.transaction_id == Transaction.id)
            & (Transaction.customer_id == current_customer.id),
        )
        .filter(
            Payment.customer_id == current_customer.id,
            (Payment.transaction_id == order_id) | (Payment.id == order_id),
        )
        .order_by(Payment.created_at.desc())
        .first()
    )

    if not row:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found.",
        )

    payment, transaction = row
    details = payment.order_details if isinstance(payment.order_details, dict) else {}
    raw_items = details.get("items") if isinstance(details.get("items"), list) else []

    items, subtotal, total_quantity = await _hydrate_order_items(raw_items)

    shipping = OrderShippingResponse(
        fullName=details.get("fullName", ""),
        phone=details.get("phone", ""),
        addressLine1=details.get("addressLine1", ""),
        addressLine2=details.get("addressLine2", ""),
        city=details.get("city", ""),
        state=details.get("state", ""),
        postalCode=details.get("postalCode", ""),
    )

    amount_inr = float(payment.amount or 0)
    # Matches your frontend DELIVERY_FEE = 40 when subtotal is present; clamps to 0 if legacy/missing
    delivery_fee = round(max(0.0, amount_inr - subtotal), 2) if subtotal > 0 else 0.0

    return CustomerOrderDetailResponse(
        order_id=payment.transaction_id or payment.id,
        transaction_id=payment.transaction_id,
        payment_id=payment.id,
        gateway_payment_id=payment.gateway_payment_id,
        status=payment.status,
        transaction_status=transaction.status if transaction else None,
        amount=amount_inr,
        amount_paise=round(amount_inr * 100),
        currency=payment.currency or "INR",
        created_at=payment.created_at,
        shipping=shipping,
        items=items,
        total_products=len(items),
        total_quantity=total_quantity,
        subtotal=subtotal,
        delivery_fee=delivery_fee,
    )