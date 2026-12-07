from abc import ABC, abstractmethod
from typing import List, Optional
from src.features.parts_request.domain.parts_request import PartsRequest


class IPartsRequestRepository(ABC):
    @abstractmethod
    async def create(self, request: PartsRequest) -> None:
        pass

    @abstractmethod
    async def find_by_id(self, request_id: str) -> Optional[PartsRequest]:
        pass

    @abstractmethod
    async def list_open_for_quoting(self, vendor_city: Optional[str] = None) -> List[PartsRequest]:
        pass

    @abstractmethod
    async def update_status(self, request_id: str, status: str) -> None:
        pass

    @abstractmethod
    async def expand_wave(self, request_id: str) -> dict:
        pass

    @abstractmethod
    async def save_draft(self, request_id: str, draft_payload: dict) -> dict:
        pass

    @abstractmethod
    async def list_clarifications(self, request_id: str) -> list[dict]:
        pass

    @abstractmethod
    async def add_clarification(self, payload: dict) -> dict:
        pass

    @abstractmethod
    async def answer_clarification(self, clarification_id: str, answer_text: Optional[str], answer_photo_url: Optional[str]) -> dict:
        pass
