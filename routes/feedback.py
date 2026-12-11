from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from models.sql.feedback import Feedback  # adjust import path if your model lives elsewhere
from mydatabase import get_db
from utility import create_uuid, get_current_admin

feedback_routes = APIRouter(prefix="/feedback", tags=["Feedback"])


class FeedbackCreate(BaseModel):
    full_name: str = Field(..., min_length=1, max_length=100)
    email: EmailStr
    phone: Optional[str] = Field(default=None, max_length=20)
    subject: str = Field(..., min_length=1, max_length=150)
    message: str = Field(..., min_length=1)


class FeedbackUpdate(BaseModel):
    full_name: Optional[str] = Field(default=None, min_length=1, max_length=100)
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(default=None, max_length=20)
    subject: Optional[str] = Field(default=None, min_length=1, max_length=150)
    message: Optional[str] = Field(default=None, min_length=1)
    is_resolved: Optional[bool] = None


class FeedbackResponse(BaseModel):
    id: str
    full_name: str
    email: str
    phone: Optional[str]
    subject: str
    message: str
    is_resolved: bool
    created_at: datetime

    class Config:
        from_attributes = True


@feedback_routes.post("/", response_model=FeedbackResponse, status_code=status.HTTP_201_CREATED)
async def create_feedback(
    payload: FeedbackCreate,
    db: Session = Depends(get_db),
):
    new_feedback = Feedback(
        id=create_uuid(),
        full_name=payload.full_name.strip(),
        email=str(payload.email).strip(),
        phone=payload.phone.strip() if payload.phone else None,
        subject=payload.subject.strip(),
        message=payload.message.strip(),
        is_resolved=False,
        created_at=datetime.now(timezone.utc),
    )
    db.add(new_feedback)
    db.commit()
    db.refresh(new_feedback)
    return new_feedback


@feedback_routes.get("/", response_model=list[FeedbackResponse])
async def list_feedback(
    is_resolved: Optional[bool] = Query(default=None),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    query = db.query(Feedback)
    if is_resolved is not None:
        query = query.filter(Feedback.is_resolved == is_resolved)
    return query.order_by(Feedback.created_at.desc()).offset(skip).limit(limit).all()


@feedback_routes.get("/{feedback_id}", response_model=FeedbackResponse)
async def get_feedback(
    feedback_id: str,
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    feedback = db.query(Feedback).filter(Feedback.id == feedback_id).first()
    if not feedback:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Feedback not found.",
        )
    return feedback


@feedback_routes.put("/{feedback_id}", response_model=FeedbackResponse)
@feedback_routes.patch("/{feedback_id}", response_model=FeedbackResponse)
async def update_feedback(
    feedback_id: str,
    payload: FeedbackUpdate,
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    feedback = db.query(Feedback).filter(Feedback.id == feedback_id).first()
    if not feedback:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Feedback not found.",
        )

    updates = payload.model_dump(exclude_unset=True)
    for field, value in updates.items():
        if isinstance(value, str):
            value = value.strip()
        if field == "email" and value is not None:
            value = str(value)
        setattr(feedback, field, value)

    db.commit()
    db.refresh(feedback)
    return feedback


@feedback_routes.delete("/{feedback_id}", status_code=status.HTTP_200_OK)
async def delete_feedback(
    feedback_id: str,
    admin: dict = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    feedback = db.query(Feedback).filter(Feedback.id == feedback_id).first()
    if not feedback:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Feedback not found.",
        )

    db.delete(feedback)
    db.commit()
    return {"message": "Feedback deleted successfully.", "id": feedback_id}