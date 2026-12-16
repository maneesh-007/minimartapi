from datetime import datetime, timezone,time
from fastapi import APIRouter, Depends, HTTPException, status
from typing import List, Optional
from pydantic import BaseModel
from sqlalchemy.orm import Session

from models.sql.customer import Customer
from models.sql.transaction import Transaction
from models.sql.payment import Payment
from mydatabase import get_db
from typing import Any, Literal
from utility import create_uuid, get_current_admin, get_current_customer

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
    items: List[CheckoutItem]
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


def _serialize_order(payload: CheckoutRequest) -> dict[str, Any]:
    if hasattr(payload, "model_dump"):
        return payload.model_dump()
    return payload.dict()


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
    order_data = _serialize_order(payload)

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
        gateway_payment_id=None,
        order_details=order_data,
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
        "order": new_payment.order_details,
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

    gateway_id = getattr(payload, "razorpay_payment_id", None)

    if payment:
        payment.status = normalized_status
        payment.amount = transaction.total_amount
        if gateway_id:
            payment.gateway_payment_id = gateway_id
    else:
        payment = Payment(
            id=create_uuid(),
            customer_id=user.id,
            transaction_id=transaction.id,
            gateway_payment_id=gateway_id,
            order_details=None,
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
        "gateway_payment_id": payment.gateway_payment_id,
        "status": transaction.status,
        "razorpay_payment_id": payload.razorpay_payment_id,
        "razorpay_order_id": payload.razorpay_order_id,
        "amount": round(transaction.total_amount * 100),  # Razorpay expects integer paise
        "currency": payment.currency,
        "order": payment.order_details,
    }


@payment_router.get("/history")
async def get_payment_history(
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    payments = db.query(Payment).order_by(Payment.created_at.desc()).all()
    return payments

@payment_router.get("/sales/{period}")
async def get_sales_by_period(
    period: Literal["daily", "monthly"],
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    now = datetime.now()

    if period == "daily":
        # From 00:00:00 today
        start_date = datetime.combine(now.date(), time.min)
    elif period == "monthly":
        # From the 1st of the current month at 00:00:00
        start_date = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    payments = (
        db.query(Payment)
        .filter(
            Payment.status == "COMPLETED",
            Payment.created_at >= start_date,
        )
        .order_by(Payment.created_at.desc())
        .all()
    )
    return payments

def _get_period_start_date(period: str) -> datetime:
    now = datetime.now(timezone.utc)
    if period == "daily":
        return datetime.combine(now.date(), time.min, tzinfo=timezone.utc)
    # monthly: from the 1st of the current month at 00:00:00 UTC
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


@payment_router.get("/transactions/{period}/{kind}")
async def get_transactions_by_period_and_kind(
    period: Literal["daily", "monthly"],
    kind: Literal["credit", "refunds"],
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    start_date = _get_period_start_date(period)

    if kind == "credit":
        return (
            db.query(Payment)
            .filter(
                Payment.status == "COMPLETED",
                Payment.created_at >= start_date,
            )
            .order_by(Payment.created_at.desc())
            .all()
        )

    # kind == "refunds"
    # Adjust the status filter if your model uses a different refund status (e.g. "REFUNDED")
    return (
        db.query(Payment)
        .filter(
            Payment.status.in_(["REFUNDED", "PARTIALLY_REFUNDED"]),
            Payment.created_at >= start_date,
        )
        .order_by(Payment.created_at.desc())
        .all()
    )


@payment_router.get("/transactions/{period}")
async def get_transactions_by_period(
    period: Literal["daily", "monthly"],
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return await get_transactions_by_period_and_kind(
        period=period,
        kind="credit",
        admin=admin,
        db=db,
    )