from fastapi import APIRouter, Depends
from utility import create_uuid

payment_router = APIRouter(prefix="/payment", tags=["Payment"])

from pydantic import BaseModel
from typing import List, Optional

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
async def create_checkout(payload: CheckoutRequest):
    checkout_id = create_uuid()
    return {
        "transaction_id": checkout_id,
        "amount": round(payload.amount * 100),  # Razorpay expects integer paise
        "currency": "INR",
    }

@payment_router.post("/status")
async def payment_success(payload: dict):
    return {"message": "Payment successful", "details": payload}
