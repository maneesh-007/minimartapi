from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from models.sql.customer import Customer
from models.sql.transaction import Transaction
from mydatabase import get_db
from utility import create_uuid, get_current_customer

payment_router = APIRouter(prefix="/payment", tags=["Payment"])


class CheckoutItem(BaseModel):
    productId: int | str
    quantity: int


class CheckoutRequest(BaseModel):
    fullName: str
    phone: str
    addressLine1: str
    addressLine2: Optional[str] = ""
    city: str
    state: str
    postalCode: str
    paymentMethod: str
    items: List[CheckoutItem]
    amount: float


@payment_router.post("/checkouts")
async def create_checkout(
    payload: CheckoutRequest,
    user: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
):
    checkout_id = create_uuid()

    new_transaction = Transaction(
        id=checkout_id,
        customer_id=user.id,
        transaction_type="purchase",
        total_amount=payload.amount,
        status="pending",
        created_at=datetime.now(timezone.utc),
    )
    db.add(new_transaction)
    db.commit()
    db.refresh(new_transaction)

    return {
        "transaction_id": checkout_id,
        "amount": round(payload.amount * 100),  # Razorpay expects integer paise
        "currency": "INR",
    }

class PaymentStatusRequest(BaseModel):
    transaction_id: str
    status: str
    razorpay_payment_id: Optional[str] = None
    razorpay_order_id: Optional[str] = None
    razorpay_signature: Optional[str] = None


@payment_router.post("/status")
async def update_payment_status(
    payload: PaymentStatusRequest,
    user: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
):
    transaction = (
        db.query(Transaction)
        .filter(
            Transaction.id == payload.transaction_id,
            Transaction.customer_id == user.id,
        )
        .first()
    )
    if not transaction:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transaction not found.",
        )

    # Normalize frontend status (e.g., "SUCCESS" -> "completed" or keep as needed)
    if payload.status.upper() == "SUCCESS":
        transaction.status = "completed"
    else:
        transaction.status = payload.status.lower()

    # Optional: store Razorpay IDs if your Transaction model has these columns
    # transaction.razorpay_payment_id = payload.razorpay_payment_id
    # transaction.razorpay_order_id = payload.razorpay_order_id
    # transaction.razorpay_signature = payload.razorpay_signature

    db.commit()
    db.refresh(transaction)

    return {
        "transaction_id": transaction.id,
        "status": transaction.status,
        "razorpay_payment_id": payload.razorpay_payment_id,
        "amount": round(transaction.total_amount * 100),  # Razorpay expects integer paise
        "currency": "INR",
    }