from typing import Any, Dict, Optional
from uuid import uuid4
import asyncio

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from src.features.governance.infrastructure.adapters.supabase_governance_repository import (
    SupabaseGovernanceRepository,
)
from src.shared_kernel.infrastructure.database.supabase_client import get_supabase_admin_client
from src.shared_kernel.infrastructure.security.auth_dependency import usuario_actual

router = APIRouter(
    dependencies=[Depends(usuario_actual)], prefix="/governance", tags=["Governance"]
)


async def _require_admin(user: dict) -> None:
    if not user.get("id"):
        return

    def _rol() -> Any:
        supabase = get_supabase_admin_client()
        return supabase.table("profiles").select("role").eq("id", user["id"]).maybe_single().execute()

    perfil = await asyncio.to_thread(_rol)
    if not perfil or not perfil.data or perfil.data.get("role") != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo Administración puede acceder a parámetros y auditoría.",
        )


def get_repo() -> SupabaseGovernanceRepository:
    return SupabaseGovernanceRepository(get_supabase_admin_client())


class UpdateSettingDTO(BaseModel):
    value_json: Dict[str, Any] = Field(..., alias="valueJson")

    class Config:
        populate_by_name = True


class UpdateTariffDTO(BaseModel):
    base_fare: float = Field(..., alias="baseFare", ge=0)
    per_kg: float = Field(..., alias="perKg", ge=0)
    estimated_hours: int = Field(..., alias="estimatedHours", ge=1)

    class Config:
        populate_by_name = True


class UpdateScheduleDTO(BaseModel):
    cutoff_time: str = Field(..., alias="cutoffTime")
    dispatch_time: str = Field(..., alias="dispatchTime")
    is_active: bool = Field(default=True, alias="isActive")

    class Config:
        populate_by_name = True


class SanctionDTO(BaseModel):
    event_type: str = Field(
        default="sanction",
        alias="eventType",
        pattern="^(anti_bypass|vendor_delay|sanction|temp_green_card|batch_override|manual_action)$",
    )
    actor_id: Optional[str] = Field(None, alias="actorId")
    actor_role: Optional[str] = Field(None, alias="actorRole")
    severity: str = Field(default="warning", pattern="^(info|warning|critical)$")
    detail: Dict[str, Any] = Field(default_factory=dict)

    class Config:
        populate_by_name = True


class GenerateSettlementDTO(BaseModel):
    vendor_id: str = Field(..., alias="vendorId")
    period_label: str = Field(..., alias="periodLabel", min_length=2)
    commission_pct: float = Field(default=3.0, alias="commissionPct", ge=0, le=30)

    class Config:
        populate_by_name = True


@router.get("/settings")
async def list_settings():
    try:
        return {"success": True, "data": await get_repo().list_settings()}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.put("/settings/{key}")
async def update_setting(key: str, payload: UpdateSettingDTO, user: dict = Depends(usuario_actual)):
    await _require_admin(user)
    try:
        updated = await get_repo().upsert_setting(key, payload.value_json, user.get("id"))
        return {"success": True, "data": updated}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/tariffs")
async def list_tariffs():
    try:
        return {"success": True, "data": await get_repo().list_tariffs()}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.put("/tariffs/{tariff_id}")
async def update_tariff(tariff_id: str, payload: UpdateTariffDTO, user: dict = Depends(usuario_actual)):
    await _require_admin(user)
    try:
        updated = await get_repo().update_tariff(tariff_id, payload.base_fare, payload.per_kg, payload.estimated_hours)
        return {"success": True, "data": updated}
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/schedules")
async def list_schedules():
    try:
        return {"success": True, "data": await get_repo().list_schedules()}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.put("/schedules/{schedule_id}")
async def update_schedule(schedule_id: str, payload: UpdateScheduleDTO, user: dict = Depends(usuario_actual)):
    await _require_admin(user)
    try:
        updated = await get_repo().update_schedule(schedule_id, payload.cutoff_time, payload.dispatch_time, payload.is_active)
        return {"success": True, "data": updated}
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/audit")
async def audit_overview():
    try:
        return {"success": True, "data": await get_repo().list_audit_overview()}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/audit/sanctions", status_code=status.HTTP_201_CREATED)
async def create_audit_sanction(payload: SanctionDTO, user: dict = Depends(usuario_actual)):
    await _require_admin(user)
    try:
        created = await get_repo().create_audit_log({
            "id": str(uuid4()),
            "event_type": payload.event_type,
            "actor_id": payload.actor_id,
            "actor_role": payload.actor_role,
            "severity": payload.severity,
            "detail": payload.detail,
            "created_by": user.get("id"),
        })
        return {"success": True, "data": created}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/metrics")
async def get_metrics():
    try:
        return {"success": True, "data": await get_repo().get_metrics()}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/settlements")
async def list_settlements():
    try:
        return {"success": True, "data": await get_repo().list_settlements()}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/settlements/generate", status_code=status.HTTP_201_CREATED)
async def generate_settlement(payload: GenerateSettlementDTO, user: dict = Depends(usuario_actual)):
    await _require_admin(user)
    try:
        created = await get_repo().generate_settlement(payload.vendor_id, payload.period_label, payload.commission_pct)
        return {"success": True, "data": created}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))
