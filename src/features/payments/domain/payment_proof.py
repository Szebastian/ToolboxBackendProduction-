from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class PaymentProof(BaseModel):
    id: str
    order_id: str
    proof_url: str
    amount: float
    reference: Optional[str] = None
    transferred_at: Optional[datetime] = None
    status: str = "pending"
    rejection_reason: Optional[str] = None
    verified_by: Optional[str] = None
    verified_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
