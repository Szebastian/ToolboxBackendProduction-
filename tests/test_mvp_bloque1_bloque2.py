import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from src.features.parts_request.application.create_parts_request_use_case import (
    CreateItemDTO,
    CreatePartsRequestInputDTO,
    CreatePartsRequestUseCase,
)
from src.features.parts_request.domain.parts_request import PartsRequest
from src.features.parts_request.domain.ports.parts_request_repository_port import IPartsRequestRepository
from src.features.vendor_quoting.application.submit_fast_quote_use_case import (
    SubmitFastQuoteUseCase,
    SubmitQuoteInputDTO,
)
from src.features.vendor_quoting.domain.ports.vendor_quote_repository_port import IVendorQuoteRepository
from src.features.vendor_quoting.domain.quote import VendorQuote


class _FakePartsRepo(IPartsRequestRepository):
    def __init__(self):
        self.created: list[PartsRequest] = []

    async def create(self, request: PartsRequest) -> None:
        self.created.append(request)

    async def find_by_id(self, request_id: str):
        return None

    async def list_open_for_quoting(self, vendor_city=None):
        return []

    async def update_status(self, request_id: str, status: str) -> None:
        pass

    async def expand_wave(self, request_id: str) -> dict:
        return {}

    async def save_draft(self, request_id: str, draft_payload: dict) -> dict:
        return {}

    async def list_clarifications(self, request_id: str) -> list[dict]:
        return []

    async def add_clarification(self, payload: dict) -> dict:
        return payload

    async def answer_clarification(self, clarification_id: str, answer_text, answer_photo_url) -> dict:
        return {}


class _FakeQuoteRepo(IVendorQuoteRepository):
    def __init__(self):
        self.created: list[VendorQuote] = []

    async def create(self, quote: VendorQuote) -> None:
        self.created.append(quote)

    async def find_by_request_id(self, request_id: str):
        return []

    async def find_by_vendor_id(self, vendor_id: str):
        return []


def test_standard_request_starts_wave_1_and_urgent_starts_wave_2():
    repo = _FakePartsRepo()
    uc = CreatePartsRequestUseCase(repo)

    std = asyncio.run(uc.execute(CreatePartsRequestInputDTO(
        customerId="cust-1",
        vehicleId="veh-1",
        urgencyLevel="STANDARD",
        originCity="Trelew",
        items=[CreateItemDTO(partName="Pastillas delanteras", positionSide="delantero")],
    )))
    urg = asyncio.run(uc.execute(CreatePartsRequestInputDTO(
        customerId="cust-1",
        vehicleId="veh-1",
        urgencyLevel="URGENT",
        originCity="Trelew",
        items=[CreateItemDTO(partName="Correa distribución")],
    )))

    assert std.current_broadcast_wave == 1
    assert urg.current_broadcast_wave == 2


def test_anti_bypass_blocks_phone_in_mounting_note():
    repo = _FakePartsRepo()
    uc = CreatePartsRequestUseCase(repo)
    with pytest.raises(ValueError):
        asyncio.run(uc.execute(CreatePartsRequestInputDTO(
            customerId="cust-1",
            vehicleId="veh-1",
            items=[CreateItemDTO(
                partName="Filtro de aceite",
                mountingNote="Llamar al 2804556677 antes de enviar",
            )],
        )))


def test_quote_oversized_surcharge_and_ttl_expiration():
    repo = _FakeQuoteRepo()
    uc = SubmitFastQuoteUseCase(repo)

    q_std = asyncio.run(uc.execute(SubmitQuoteInputDTO(
        partsRequestId="req-1",
        vendorId="ven-1",
        totalAmount=45000,
        packageSize="standard",
        oversizedSurcharge=5000,
    )))
    q_big = asyncio.run(uc.execute(SubmitQuoteInputDTO(
        partsRequestId="req-1",
        vendorId="ven-2",
        totalAmount=120000,
        packageSize="oversized",
        oversizedSurcharge=6500,
        validityHours=12,
    )))

    assert q_std.oversized_surcharge == 0.0
    assert q_big.package_size == "oversized"
    assert q_big.oversized_surcharge == 6500
    assert not q_big.is_expired()

    expired = VendorQuote(
        id="q-old",
        parts_request_id="req-1",
        expires_at=datetime.now(timezone.utc) - timedelta(minutes=5),
    )
    assert expired.is_expired()
