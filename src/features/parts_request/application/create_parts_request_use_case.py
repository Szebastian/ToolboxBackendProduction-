import uuid
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

from src.features.parts_request.domain.parts_request import PartsRequest, RequestItem
from src.features.parts_request.domain.ports.parts_request_repository_port import IPartsRequestRepository
from src.shared_kernel.domain.anti_bypass import assert_clean_text


class CreateItemDTO(BaseModel):
    part_name: str = Field(..., alias="partName")
    part_number: Optional[str] = Field(None, alias="partNumber")
    description: Optional[str] = None
    quantity: Optional[int] = 1
    sample_photo_url: Optional[str] = Field(None, alias="samplePhotoUrl")
    position_side: Optional[str] = Field(None, alias="positionSide")
    variant_spec: Optional[str] = Field(None, alias="variantSpec")
    mounting_note: Optional[str] = Field(None, alias="mountingNote")

    class Config:
        populate_by_name = True


class CreatePartsRequestInputDTO(BaseModel):
    customer_id: str = Field(..., alias="customerId")
    vehicle_id: str = Field(..., alias="vehicleId")
    is_delegated: bool = Field(default=False, alias="isDelegated")
    urgency_level: Optional[str] = Field(default="STANDARD", alias="urgencyLevel")
    origin_city: Optional[str] = Field(default="Trelew", alias="originCity")
    mechanic_id: Optional[str] = Field(None, alias="mechanicId")
    payer_id: Optional[str] = Field(None, alias="payerId")
    receiver_id: Optional[str] = Field(None, alias="receiverId")
    requires_owner_approval: bool = Field(default=False, alias="requiresOwnerApproval")
    draft_payload: Optional[Dict[str, Any]] = Field(None, alias="draftPayload")
    items: Optional[List[CreateItemDTO]] = []

    class Config:
        populate_by_name = True


def _clean(value: Optional[str], field: str) -> Optional[str]:
    assert_clean_text(value, field)
    return value


class CreatePartsRequestUseCase:
    def __init__(self, request_repo: IPartsRequestRepository):
        self.request_repo = request_repo

    async def execute(self, dto: CreatePartsRequestInputDTO) -> PartsRequest:
        request_id = str(uuid.uuid4())
        urgency = (dto.urgency_level or "STANDARD").upper()
        if dto.requires_owner_approval:
            status = "PENDING_OWNER_APPROVAL"
        elif dto.is_delegated:
            status = "PENDING_MECHANIC"
        else:
            status = "OPEN_FOR_QUOTING"

        # Urgencias salen directo a Ola 2 (corredor completo); estándar arranca en Ola 1 (local).
        wave = 2 if urgency == "URGENT" else 1

        items = [
            RequestItem(
                id=str(uuid.uuid4()),
                part_name=_clean(i.part_name, "nombre de la pieza") or i.part_name,
                part_number=i.part_number,
                description=_clean(i.description, "detalle de la pieza"),
                quantity=i.quantity or 1,
                sample_photo_url=i.sample_photo_url,
                is_technical_specified=not dto.is_delegated,
                position_side=i.position_side,
                variant_spec=_clean(i.variant_spec, "variante técnica"),
                mounting_note=_clean(i.mounting_note, "nota de montaje"),
            )
            for i in (dto.items or [])
        ]

        request = PartsRequest(
            id=request_id,
            customer_id=dto.customer_id,
            vehicle_id=dto.vehicle_id,
            status=status,
            is_delegated=dto.is_delegated,
            urgency_level=urgency,
            origin_city=dto.origin_city or "Trelew",
            current_broadcast_wave=wave,
            mechanic_id=dto.mechanic_id,
            payer_id=dto.payer_id,
            receiver_id=dto.receiver_id,
            draft_payload=dto.draft_payload,
            items=items,
        )

        await self.request_repo.create(request)
        return request
