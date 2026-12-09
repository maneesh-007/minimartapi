from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from models.sql.customer import Customer
from models.sql.transaction import Transaction
from models.sql.payment import Payment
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


class CheckoutRequest(BaseModel):
    amount: float


class PaymentStatusRequest(BaseModel):
    transaction_id: str
    status: str
    razorpay_payment_id: Optional[str] = None
    razorpay_order_id: Optional[str] = None
    razorpay_signature: Optional[str] = None


def _normalize_status(raw_status: str) -> str:
    upper = raw_status.strip().upper()
    if upper == "SUCCESS":
        return "COMPLETED"
    return upper


@payment_router.post("/checkouts")
async def create_checkout(
    payload: CheckoutRequest,
    user: Customer = Depends(get_current_customer),
    db: Session = Depends(get_db),
):
    if payload.amount <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Amount must be greater than zero.",
        )

    now = datetime.now(timezone.utc)
    checkout_id = create_uuid()
    payment_id = create_uuid()
    currency = "INR"

    new_transaction = Transaction(
        id=checkout_id,
        customer_id=user.id,
        transaction_type="purchase",
        total_amount=payload.amount,
        status="PENDING",
        created_at=now,
    )

    new_payment = Payment(
        id=payment_id,
        customer_id=user.id,
        transaction_id=checkout_id,
        amount=payload.amount,
        currency=currency,
        status="PENDING",
        created_at=now,
    )

    db.add(new_transaction)
    db.add(new_payment)
    db.commit()
    db.refresh(new_transaction)
    db.refresh(new_payment)

    return {
        "transaction_id": new_transaction.id,
        "payment_id": new_payment.id,
        "amount": round(new_transaction.total_amount * 100),  # Razorpay expects integer paise
        "currency": new_payment.currency,
    }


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

    normalized_status = _normalize_status(payload.status)
    transaction.status = normalized_status

    payment = (
        db.query(Payment)
        .filter(
            Payment.transaction_id == transaction.id,
            Payment.customer_id == user.id,
        )
        .first()
    )

    if payment:
        payment.status = normalized_status
        payment.amount = transaction.total_amount
    else:
        payment = Payment(
            id=create_uuid(),
            customer_id=user.id,
            transaction_id=transaction.id,
            amount=transaction.total_amount,
            currency="INR",
            status=normalized_status,
            created_at=datetime.now(timezone.utc),
        )
        db.add(payment)

    db.commit()
    db.refresh(transaction)
    db.refresh(payment)

    return {
        "transaction_id": transaction.id,
        "payment_id": payment.id,
        "status": transaction.status,
        "razorpay_payment_id": payload.razorpay_payment_id,
        "razorpay_order_id": payload.razorpay_order_id,
        "amount": round(transaction.total_amount * 100),  # Razorpay expects integer paise
        "currency": payment.currency,
    }