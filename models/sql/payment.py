from mydatabase import Base
from sqlalchemy import String, Integer, Float, DateTime

from sqlalchemy.orm import Mapped, mapped_column

class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    customer_id: Mapped[str] = mapped_column(String(255))
    transaction_id: Mapped[str] = mapped_column(String(255), unique=True)
    amount: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[DateTime] = mapped_column(DateTime)