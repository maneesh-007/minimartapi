from datetime import datetime, timezone, time
from fastapi import APIRouter, Depends, HTTPException, status
from typing import List, Optional, Any, Literal
from pydantic import BaseModel
from sqlalchemy.orm import Session
import httpx
import os
from dotenv import load_dotenv

from models.sql.customer import Customer
from models.sql.transaction import Transaction
from models.sql.payment import Payment
from mydatabase import get_db
from utility import create_uuid, get_current_admin, get_current_customer
from notifications.sse_manager import admin_notification_broker

load_dotenv()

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


RAZORPAY_API_BASE = os.getenv("RAZORPAY_API_BASE", "https://api.razorpay.com/v1")
RAZORPAY_KEY_ID = os.getenv("RAZORPAY_KEY_ID")
RAZORPAY_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET")


def _normalize_status(raw_status: str) -> str:
    upper = raw_status.strip().upper()
    if upper == "SUCCESS":
        return "COMPLETED"
    return upper


def _serialize_order(payload: CheckoutRequest) -> dict[str, Any]:
    if hasattr(payload, "model_dump"):
        return payload.model_dump()
    return payload.dict()


def _build_order_notification(payment: Payment, transaction: Transaction) -> dict[str, Any]:
    order_id = transaction.id or payment.id
    amount = float(payment.amount or transaction.total_amount or 0)
    currency = payment.currency or "INR"
    now_utc = datetime.now(timezone.utc)

    return {
        "id": payment.id,
        "order_id": order_id,
        "payment_id": payment.id,
        "transaction_id": transaction.id,
        "gateway_payment_id": payment.gateway_payment_id,
        "amount": amount,
        "currency": currency,
        "title": "New order placed",
        "message": (
            f"Order {order_id}: A new order has been placed. "
            "Check your recent payments or transactions."
        ),
        "time": now_utc.strftime("%H:%M UTC"),
        "read": False,
        "path": "/system/admin/transactions/daily/credit",
    }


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
    previous_status = (transaction.status or "").upper()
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
    previous_payment_status = (payment.status or "").upper() if payment else ""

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

    became_completed = (
        normalized_status == "COMPLETED"
        and previous_status != "COMPLETED"
        and previous_payment_status != "COMPLETED"
    )
    if became_completed:
        await admin_notification_broker.publish_order_placed(
            _build_order_notification(payment, transaction)
        )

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
        start_date = datetime.combine(now.date(), time.min)
    else:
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


class CapturePaymentRequest(BaseModel):
    amount_paise: Optional[int] = None
    currency: str = "INR"


class RefundPaymentRequest(BaseModel):
    amount_paise: Optional[int] = None
    reason: Optional[str] = "Admin refund"


def _get_razorpay_auth() -> tuple[str, str]:
    if not RAZORPAY_KEY_ID or not RAZORPAY_KEY_SECRET:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Razorpay credentials are not configured on the server.",
        )
    return (RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET)


def _find_payment_by_ref(db: Session, payment_ref: str) -> Payment:
    payment = (
        db.query(Payment)
        .filter(
            (Payment.gateway_payment_id == payment_ref)
            | (Payment.id == payment_ref)
            | (Payment.transaction_id == payment_ref)
        )
        .first()
    )
    if not payment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Payment record not found.",
        )
    return payment


@payment_router.post("/transactions/{payment_ref}/capture")
async def capture_payment(
    payment_ref: str,
    payload: Optional[CapturePaymentRequest] = None,
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    payment = _find_payment_by_ref(db, payment_ref)
    razorpay_payment_id = payment.gateway_payment_id

    if not razorpay_payment_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No Razorpay payment ID associated with this record.",
        )

    current_status = (payment.status or "").upper()
    if current_status in {"CAPTURED", "COMPLETED", "PAID"}:
        return {
            "message": "Payment is already captured.",
            "payment_id": payment.id,
            "gateway_payment_id": razorpay_payment_id,
            "status": payment.status,
        }

    amount_paise = (
        payload.amount_paise
        if payload and payload.amount_paise is not None
        else round(float(payment.amount) * 100)
    )
    currency = payload.currency if payload and payload.currency else (payment.currency or "INR")

    if amount_paise <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Capture amount must be greater than zero.",
        )

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"{RAZORPAY_API_BASE}/payments/{razorpay_payment_id}/capture",
            auth=_get_razorpay_auth(),
            json={"amount": amount_paise, "currency": currency},
        )

    rzp_data = resp.json() if resp.content else {}
    if resp.status_code >= 400:
        err_msg = (
            rzp_data.get("error", {}).get("description")
            or rzp_data.get("error", {}).get("reason")
            or f"Razorpay capture failed ({resp.status_code})"
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=err_msg)

    previous_payment_status = (payment.status or "").upper()
    payment.status = "COMPLETED"
    transaction = db.query(Transaction).filter(Transaction.id == payment.transaction_id).first()
    previous_tx_status = (transaction.status or "").upper() if transaction else ""
    if transaction:
        transaction.status = "COMPLETED"

    db.commit()
    db.refresh(payment)

    if transaction and previous_payment_status != "COMPLETED" and previous_tx_status != "COMPLETED":
        await admin_notification_broker.publish_order_placed(
            _build_order_notification(payment, transaction)
        )

    return {
        "message": "Payment captured successfully.",
        "payment_id": payment.id,
        "gateway_payment_id": razorpay_payment_id,
        "status": payment.status,
        "razorpay_status": rzp_data.get("status"),
    }


@payment_router.post("/transactions/{payment_ref}/refund")
async def refund_payment(
    payment_ref: str,
    payload: Optional[RefundPaymentRequest] = None,
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    payment = _find_payment_by_ref(db, payment_ref)
    razorpay_payment_id = payment.gateway_payment_id

    if not razorpay_payment_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No Razorpay payment ID associated with this record.",
        )

    current_status = (payment.status or "").upper()
    if current_status == "AUTHORIZED":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Capture an AUTHORIZED payment before refunding it.",
        )

    body: dict[str, Any] = {}
    if payload and payload.amount_paise is not None:
        if payload.amount_paise <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Refund amount must be greater than zero.",
            )
        body["amount"] = payload.amount_paise

    if payload and payload.reason:
        body["notes"] = {"reason": payload.reason}

    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            f"{RAZORPAY_API_BASE}/payments/{razorpay_payment_id}/refund",
            auth=_get_razorpay_auth(),
            json=body,
        )

    rzp_data = resp.json() if resp.content else {}
    if resp.status_code >= 400:
        err_msg = (
            rzp_data.get("error", {}).get("description")
            or rzp_data.get("error", {}).get("reason")
            or f"Razorpay refund failed ({resp.status_code})"
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=err_msg)

    is_partial = (
        payload is not None
        and payload.amount_paise is not None
        and payload.amount_paise < round(float(payment.amount) * 100)
    )
    new_status = "PARTIALLY_REFUNDED" if is_partial else "REFUNDED"

    payment.status = new_status
    transaction = db.query(Transaction).filter(Transaction.id == payment.transaction_id).first()
    if transaction:
        transaction.status = new_status

    db.commit()
    db.refresh(payment)

    return {
        "message": "Refund processed successfully.",
        "refund_id": rzp_data.get("id"),
        "payment_id": payment.id,
        "gateway_payment_id": razorpay_payment_id,
        "status": payment.status,
    }