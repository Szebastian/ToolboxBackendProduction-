from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional


@dataclass
class VendorQuote:
    id: str
    parts_request_id: str
    vendor_id: Optional[str] = None
    total_amount: float = 0.0
    currency: str = "ARS"
    validity_hours: int = 24
    expires_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    status: str = "SUBMITTED"
    notes: Optional[str] = None
    item_photo_url: Optional[str] = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    # Proyección pública (vista buyer_visible_quotes): sin identidad del local.
    part_brand: Optional[str] = None
    item_condition: Optional[str] = None
    branch_city: Optional[str] = None
    package_size: str = "standard"
    oversized_surcharge: float = 0.0
    prep_confirmed_at: Optional[str] = None
    stock_issue_reported_at: Optional[str] = None

    def is_expired(self) -> bool:
        now = datetime.now(timezone.utc)
        exp = self.expires_at if self.expires_at.tzinfo else self.expires_at.replace(tzinfo=timezone.utc)
        return now > exp
