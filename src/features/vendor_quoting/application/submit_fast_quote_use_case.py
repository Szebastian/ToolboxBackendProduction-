import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from pydantic import BaseModel, Field

from src.features.vendor_quoting.domain.ports.vendor_quote_repository_port import IVendorQuoteRepository
from src.features.vendor_quoting.domain.quote import VendorQuote
from src.shared_kernel.domain.anti_bypass import assert_clean_text


class SubmitQuoteInputDTO(BaseModel):
    parts_request_id: str = Field(..., alias="partsRequestId")
    vendor_id: str = Field(..., alias="vendorId")
    total_amount: float = Field(..., alias="totalAmount")
    currency: Optional[str] = "ARS"
    validity_hours: Optional[int] = Field(default=24, alias="validityHours", ge=1, le=168)
    notes: Optional[str] = None
    item_photo_url: Optional[str] = Field(None, alias="itemPhotoUrl")
    part_brand: Optional[str] = Field(None, alias="partBrand")
    item_condition: Optional[str] = Field(None, alias="itemCondition")
    package_size: str = Field(default="standard", alias="packageSize", pattern="^(standard|oversized)$")
    oversized_surcharge: float = Field(default=0.0, alias="oversizedSurcharge", ge=0)

    class Config:
        populate_by_name = True


class SubmitFastQuoteUseCase:
    def __init__(self, quote_repo: IVendorQuoteRepository, catalog_repo=None):
        self.quote_repo = quote_repo
        self.catalog_repo = catalog_repo

    async def execute(self, dto: SubmitQuoteInputDTO) -> VendorQuote:
        if dto.total_amount <= 0:
            raise ValueError("El monto total debe ser mayor a 0.")

        # Regla anti-bypass: la nota y la marca son texto libre que ve el
        # comprador; no pueden contener teléfonos, enlaces ni direcciones.
        assert_clean_text(dto.notes, "detalle de la cotización")
        assert_clean_text(dto.part_brand, "marca del repuesto")

        validity = dto.validity_hours or 24
        expires_at = datetime.now(timezone.utc) + timedelta(hours=validity)

        quote = VendorQuote(
            id=str(uuid.uuid4()),
            parts_request_id=dto.parts_request_id,
            vendor_id=dto.vendor_id,
            total_amount=dto.total_amount,
            currency=dto.currency or "ARS",
            validity_hours=validity,
            expires_at=expires_at,
            status="SUBMITTED",
            notes=dto.notes,
            item_photo_url=dto.item_photo_url,
            part_brand=dto.part_brand,
            item_condition=dto.item_condition,
            package_size=dto.package_size,
            oversized_surcharge=dto.oversized_surcharge if dto.package_size == "oversized" else 0.0,
        )

        await self.quote_repo.create(quote)

        if self.catalog_repo is not None and dto.item_photo_url:
            await self.catalog_repo.upsert_from_quote(
                parts_request_id=dto.parts_request_id,
                photo_url=dto.item_photo_url,
                price=dto.total_amount,
                currency=dto.currency or "ARS",
                vendor_id=dto.vendor_id,
                quote_id=quote.id,
            )

        return quote
