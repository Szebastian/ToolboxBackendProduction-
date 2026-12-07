from abc import ABC, abstractmethod
from typing import Optional
from src.features.mechanics.domain.mechanic import Mechanic


class IMechanicRepository(ABC):
    @abstractmethod
    async def list_enabled(self, limit: int = 50) -> list[Mechanic]:
        ...

    @abstractmethod
    async def create_mechanic_account(
        self,
        email: str,
        password: str,
        full_name: str,
        business_name: Optional[str],
        phone: Optional[str],
        city: Optional[str],
    ) -> dict:
        ...

    @abstractmethod
    async def grant_authorization(
        self,
        vehicle_id: str,
        owner_id: str,
        mechanic_id: str,
        expires_at: str,
    ) -> dict:
        ...

    @abstractmethod
    async def revoke_authorization(self, auth_id: str, owner_id: Optional[str] = None) -> dict:
        ...

    @abstractmethod
    async def list_authorizations(
        self,
        owner_id: Optional[str] = None,
        mechanic_id: Optional[str] = None,
        vehicle_id: Optional[str] = None,
    ) -> list[dict]:
        ...

    @abstractmethod
    async def create_temporary_client_vehicle(self, payload: dict) -> dict:
        ...
