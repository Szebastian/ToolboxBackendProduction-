from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional


@dataclass
class RequestItem:
    id: str
    part_name: str
    quantity: int = 1
    part_number: Optional[str] = None
    description: Optional[str] = None
    sample_photo_url: Optional[str] = None
    is_technical_specified: bool = False
    position_side: Optional[str] = None
    variant_spec: Optional[str] = None
    mounting_note: Optional[str] = None


@dataclass
class PartsRequest:
    id: str
    customer_id: str
    vehicle_id: str
    status: str
    is_delegated: bool
    urgency_level: str = "STANDARD"
    origin_city: Optional[str] = None
    current_broadcast_wave: int = 1
    mechanic_id: Optional[str] = None
    payer_id: Optional[str] = None
    receiver_id: Optional[str] = None
    draft_payload: Optional[Dict[str, Any]] = None
    items: List[RequestItem] = field(default_factory=list)
    created_at: datetime = field(default_factory=datetime.utcnow)
