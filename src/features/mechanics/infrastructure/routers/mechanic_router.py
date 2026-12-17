from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from src.features.mechanics.infrastructure.adapters.supabase_mechanic_repository import (
    SupabaseMechanicRepository,
)
from src.shared_kernel.infrastructure.database.supabase_client import get_supabase_admin_client
from src.shared_kernel.infrastructure.security.auth_dependency import usuario_actual
import asyncio

router = APIRouter(
    dependencies=[Depends(usuario_actual)], prefix="/mechanics", tags=["Mechanics"]
)


def get_mechanic_repo() -> SupabaseMechanicRepository:
    return SupabaseMechanicRepository(get_supabase_admin_client())


class CreateMechanicDTO(BaseModel):
    email: str
    password: str = Field(min_length=6)
    full_name: str = Field(..., alias="fullName", min_length=2)
    business_name: Optional[str] = Field(None, alias="businessName")
    phone: Optional[str] = None
    city: Optional[str] = None

    class Config:
        populate_by_name = True


class GrantAuthorizationDTO(BaseModel):
    vehicle_id: str = Field(..., alias="vehicleId")
    owner_id: Optional[str] = Field(None, alias="ownerId")
    mechanic_id: str = Field(..., alias="mechanicId")
    hours: int = Field(default=72, ge=1, le=720)

    class Config:
        populate_by_name = True


class TemporaryVehicleDTO(BaseModel):
    mechanic_id: Optional[str] = Field(None, alias="mechanicId")
    owner_name: str = Field(..., alias="ownerName", min_length=2)
    owner_phone: Optional[str] = Field(None, alias="ownerPhone")
    city: Optional[str] = None
    license_plate: str = Field(..., alias="licensePlate", min_length=5)
    brand: str
    model: str
    year: int = Field(ge=1950, le=2035)
    vin: Optional[str] = None
    engine_details: Optional[str] = Field(None, alias="engineDetails")
    green_card_url: Optional[str] = Field(None, alias="greenCardUrl")
    hours: int = Field(default=72, ge=1, le=720)

    class Config:
        populate_by_name = True


@router.get("/")
async def list_enabled_mechanics(limit: int = 50):
    """Lista los mecánicos habilitados de la red (perfiles con role='mechanic')."""
    try:
        repo = get_mechanic_repo()
        mechanics = await repo.list_enabled(limit)
        return {"success": True, "data": [m.to_dict() for m in mechanics]}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/", status_code=status.HTTP_201_CREATED)
async def create_mechanic(payload: CreateMechanicDTO, user: dict = Depends(usuario_actual)):
    """Alta directa de mecánico habilitado por Administración (feature #49)."""
    if user.get("id"):
        supabase = get_supabase_admin_client()
        perfil = await asyncio.to_thread(supabase.table("profiles").select("role").eq("id", user["id"]).maybe_single().execute)
        if not perfil or not perfil.data or perfil.data.get("role") != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Solo Administración puede dar de alta mecánicos.",
            )
    try:
        repo = get_mechanic_repo()
        created = await repo.create_mechanic_account(
            email=payload.email,
            password=payload.password,
            full_name=payload.full_name,
            business_name=payload.business_name,
            phone=payload.phone,
            city=payload.city,
        )
        return {"success": True, "data": created}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.post("/authorizations", status_code=status.HTTP_201_CREATED)
async def grant_authorization(payload: GrantAuthorizationDTO, user: dict = Depends(usuario_actual)):
    """El dueño habilita permiso temporal a un mecánico sobre un vehículo (feature #10)."""
    owner_id = payload.owner_id or user.get("id")
    if not owner_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="ownerId es obligatorio.")
    expires_at = (datetime.now(timezone.utc) + timedelta(hours=payload.hours)).isoformat()
    try:
        repo = get_mechanic_repo()
        auth = await repo.grant_authorization(
            vehicle_id=payload.vehicle_id,
            owner_id=owner_id,
            mechanic_id=payload.mechanic_id,
            expires_at=expires_at,
        )
        return {"success": True, "data": auth}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/authorizations/{auth_id}/revoke")
async def revoke_authorization(auth_id: str, owner_id: Optional[str] = Query(default=None, alias="ownerId"), user: dict = Depends(usuario_actual)):
    """Revoca en cualquier momento la autorización de un mecánico (feature #10)."""
    effective_owner = owner_id or user.get("id")
    try:
        repo = get_mechanic_repo()
        revoked = await repo.revoke_authorization(auth_id, effective_owner)
        return {"success": True, "data": revoked}
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/authorizations")
async def list_authorizations(
    owner_id: Optional[str] = Query(default=None, alias="ownerId"),
    mechanic_id: Optional[str] = Query(default=None, alias="mechanicId"),
    vehicle_id: Optional[str] = Query(default=None, alias="vehicleId"),
):
    """Lista autorizaciones temporales por dueño, mecánico o vehículo."""
    try:
        repo = get_mechanic_repo()
        data = await repo.list_authorizations(owner_id=owner_id, mechanic_id=mechanic_id, vehicle_id=vehicle_id)
        return {"success": True, "data": data}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/temporary-vehicles", status_code=status.HTTP_201_CREATED)
async def create_temporary_vehicle(payload: TemporaryVehicleDTO, user: dict = Depends(usuario_actual)):
    """Alta temporal por tarjeta verde para cliente sin cuenta / adulto mayor (feature #24)."""
    mechanic_id = payload.mechanic_id or user.get("id")
    if not mechanic_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="mechanicId es obligatorio.")
    expires_at = (datetime.now(timezone.utc) + timedelta(hours=payload.hours)).isoformat()
    try:
        repo = get_mechanic_repo()
        data = await repo.create_temporary_client_vehicle({
            "mechanic_id": mechanic_id,
            "owner_name": payload.owner_name,
            "owner_phone": payload.owner_phone,
            "city": payload.city,
            "license_plate": payload.license_plate,
            "brand": payload.brand,
            "model": payload.model,
            "year": payload.year,
            "vin": payload.vin,
            "engine_details": payload.engine_details,
            "green_card_url": payload.green_card_url,
            "expires_at": expires_at,
        })
        return {"success": True, "data": data}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))
