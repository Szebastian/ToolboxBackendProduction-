from datetime import datetime, timezone
from typing import Optional
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from src.features.logistics.domain.corridor import (
    CORRIDOR_CITIES,
    ORIGIN_CITY,
    is_corridor_city,
    next_cutoff,
)
from src.features.logistics.infrastructure.adapters.supabase_logistics_repository import (
    SupabaseLogisticsRepository,
)
from src.shared_kernel.infrastructure.database.supabase_client import get_supabase_admin_client
from src.shared_kernel.infrastructure.security.auth_dependency import usuario_actual
import asyncio

router = APIRouter(
    dependencies=[Depends(usuario_actual)], prefix="/logistics", tags=["Logistics"]
)


def get_logistics_repo() -> SupabaseLogisticsRepository:
    return SupabaseLogisticsRepository(get_supabase_admin_client())


class EnsureLegsDTO(BaseModel):
    order_id: str = Field(..., alias="orderId")
    batch_id: Optional[str] = Field(None, alias="batchId")
    origin_city: str = Field(default=ORIGIN_CITY, alias="originCity")
    destination_city: str = Field(..., alias="destinationCity")
    courier_id: Optional[str] = Field(None, alias="courierId")

    class Config:
        populate_by_name = True


class OriginCheckDTO(BaseModel):
    ok: bool
    photo_url: Optional[str] = Field(None, alias="photoUrl")
    discrepancy_reason: Optional[str] = Field(None, alias="discrepancyReason")

    class Config:
        populate_by_name = True


class CompleteDeliveryDTO(BaseModel):
    photo_url: str = Field(..., alias="photoUrl", min_length=4)
    no_return_confirmed: bool = Field(..., alias="noReturnConfirmed")
    notes: Optional[str] = None

    class Config:
        populate_by_name = True


class ReportIncidentDTO(BaseModel):
    leg_id: Optional[str] = Field(None, alias="legId")
    batch_id: Optional[str] = Field(None, alias="batchId")
    order_id: Optional[str] = Field(None, alias="orderId")
    courier_id: Optional[str] = Field(None, alias="courierId")
    incident_type: str = Field(
        ...,
        alias="incidentType",
        pattern="^(crash|robbery|breakdown|door_absent|store_closed)$",
    )
    photo_url: Optional[str] = Field(None, alias="photoUrl")
    notes: Optional[str] = None

    class Config:
        populate_by_name = True


class AuthorizedReceiverDTO(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    dni: str = Field(..., min_length=6, max_length=30)


class OverrideBatchDTO(BaseModel):
    status: str = Field(..., pattern="^(open|closed|dispatched|frozen)$")
    reason: str = Field(..., min_length=3, max_length=300)


@router.get("/cutoff")
async def get_cutoff(city: str = Query(default=ORIGIN_CITY)):
    """Próxima salida (media mañana / media tarde) y minutos hasta el corte."""
    if not is_corridor_city(city):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Ciudad fuera del corredor. Opciones: {', '.join(CORRIDOR_CITIES)}.",
        )
    try:
        return {"success": True, "data": next_cutoff(city)}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/tariff")
async def get_tariff(
    origin: str = Query(default=ORIGIN_CITY),
    destination: str = Query(...),
    weight_kg: float = Query(default=1.0, alias="weightKg", gt=0),
):
    """Arancel interurbano por tramo. El peso base es 1 kg."""
    if not is_corridor_city(origin) or not is_corridor_city(destination):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Tramo fuera del corredor. Opciones: {', '.join(CORRIDOR_CITIES)}.",
        )
    if origin == destination:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El origen y el destino deben ser ciudades distintas.",
        )
    try:
        repo = get_logistics_repo()
        tariff = await repo.find_tariff(origin, destination)
        if not tariff:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No hay arancel configurado para {origin} → {destination}.",
            )
        total = round(float(tariff["base_fare"]) + float(tariff["per_kg"]) * weight_kg, 2)
        return {
            "success": True,
            "data": {
                "origin": origin,
                "destination": destination,
                "weightKg": weight_kg,
                "baseFare": float(tariff["base_fare"]),
                "perKg": float(tariff["per_kg"]),
                "estimatedHours": tariff["estimated_hours"],
                "total": total,
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/batches")
async def list_batches(city: str | None = None, date: str | None = None):
    """Tandas del día con su corte y cupo (panel admin)."""
    try:
        repo = get_logistics_repo()
        batches = await repo.list_batches(city=city, dispatch_date=date)
        for batch in batches:
            batch["used"] = await repo.orders_in_batch(batch["id"])
        return {"success": True, "data": batches}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/legs/ensure", status_code=status.HTTP_201_CREATED)
async def ensure_order_legs(payload: EnsureLegsDTO):
    """Genera los tramos logísticos (local o 3 tramos interurbanos) para una orden (#41)."""
    try:
        repo = get_logistics_repo()
        legs = await repo.ensure_order_legs(
            order_id=payload.order_id,
            batch_id=payload.batch_id,
            origin_city=payload.origin_city,
            destination_city=payload.destination_city,
            courier_id=payload.courier_id,
        )
        return {"success": True, "data": legs}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/routes")
async def list_route_legs(
    courier_id: Optional[str] = Query(default=None, alias="courierId"),
    batch_id: Optional[str] = Query(default=None, alias="batchId"),
    leg_status: Optional[str] = Query(default=None, alias="status"),
    order_id: Optional[str] = Query(default=None, alias="orderId"),
):
    """Hoja de ruta multi-tarea ordenada por salida y tramo (#39)."""
    try:
        repo = get_logistics_repo()
        legs = await repo.list_route_legs(
            courier_id=courier_id, batch_id=batch_id, status=leg_status, order_id=order_id
        )
        return {"success": True, "data": legs}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/legs/{leg_id}/origin-check")
async def origin_consistency_check(leg_id: str, payload: OriginCheckDTO, user: dict = Depends(usuario_actual)):
    """Filtro de consistencia en origen; frena el retiro ante discrepancias (#40)."""
    repo = get_logistics_repo()
    leg = await repo.find_leg(leg_id)
    if not leg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tramo no encontrado.")
    if not payload.ok and not (payload.discrepancy_reason or "").strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Indicá el motivo de la discrepancia.")
    try:
        new_status = "in_progress" if payload.ok else "blocked_discrepancy"
        updated = await repo.update_leg(leg_id, {
            "origin_check_ok": payload.ok,
            "origin_check_photo_url": payload.photo_url,
            "origin_discrepancy_reason": payload.discrepancy_reason,
            "status": new_status,
        })
        await repo.add_order_event(
            leg["order_id"],
            "origin_check_passed" if payload.ok else "origin_discrepancy_blocked",
            "courier",
            user.get("id"),
            {"legId": leg_id, "reason": payload.discrepancy_reason},
        )
        await repo.emit_outbox(
            "delivery.origin_check",
            {"orderId": leg["order_id"], "legId": leg_id, "ok": payload.ok},
            f"origin_check:{leg_id}:{new_status}",
        )
        return {"success": True, "data": updated}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/legs/{leg_id}/arrived-city")
async def mark_arrived_city(leg_id: str, user: dict = Depends(usuario_actual)):
    """Registra arribo a ciudad de destino y dispara aviso al comprador (#20, #41)."""
    repo = get_logistics_repo()
    leg = await repo.find_leg(leg_id)
    if not leg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tramo no encontrado.")
    try:
        updated = await repo.update_leg(leg_id, {"status": "arrived_city"})
        await repo.add_order_event(
            leg["order_id"],
            "arrived_destination_city",
            "courier",
            user.get("id"),
            {"legId": leg_id, "city": leg["destination_city"]},
        )
        await repo.emit_outbox(
            "delivery.arrived_city",
            {"orderId": leg["order_id"], "city": leg["destination_city"]},
            f"arrived:{leg_id}",
        )
        return {"success": True, "data": updated}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/legs/{leg_id}/door-arrived")
async def mark_door_arrived(leg_id: str):
    """Inicia el reloj de espera breve en puerta (#42)."""
    repo = get_logistics_repo()
    now = datetime.now(timezone.utc).isoformat()
    try:
        updated = await repo.update_leg(leg_id, {"door_arrived_at": now, "status": "in_progress"})
        return {"success": True, "data": updated}
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/legs/{leg_id}/deliver")
async def complete_delivery_no_return(leg_id: str, payload: CompleteDeliveryDTO, user: dict = Depends(usuario_actual)):
    """Cierre con foto de entrega y conformidad presencial sin devolución (#17, #43)."""
    if not payload.no_return_confirmed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Regla obligatoria: el receptor debe confirmar chequeo en entrega = sin devolución.",
        )
    repo = get_logistics_repo()
    leg = await repo.find_leg(leg_id)
    if not leg:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tramo no encontrado.")
    if leg.get("status") == "frozen":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La tanda está congelada por incidente crítico; Administración debe liberarla primero.",
        )
    now = datetime.now(timezone.utc).isoformat()
    try:
        updated = await repo.update_leg(leg_id, {
            "status": "delivered",
            "delivery_photo_url": payload.photo_url,
            "no_return_confirmed": True,
            "delivered_at": now,
            "notes": payload.notes,
        })
        await repo.complete_order_delivery(leg["order_id"], payload.photo_url)
        await repo.add_order_event(
            leg["order_id"],
            "delivered_no_return",
            "courier",
            user.get("id"),
            {"legId": leg_id, "photoUrl": payload.photo_url},
        )
        await repo.emit_outbox(
            "delivery.completed",
            {"orderId": leg["order_id"], "legId": leg_id, "deliveredAt": now},
            f"delivered:{leg_id}",
        )
        return {"success": True, "data": updated}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/incidents", status_code=status.HTTP_201_CREATED)
async def report_delivery_incident(payload: ReportIncidentDTO, user: dict = Depends(usuario_actual)):
    """Reporta incidencia en puerta o incidente crítico (congela toda la tanda) (#42, #44)."""
    is_critical = payload.incident_type in ("crash", "robbery", "breakdown")
    repo = get_logistics_repo()
    try:
        incident = await repo.create_incident({
            "id": str(uuid4()),
            "leg_id": payload.leg_id,
            "batch_id": payload.batch_id,
            "order_id": payload.order_id,
            "courier_id": payload.courier_id or user.get("id"),
            "incident_type": payload.incident_type,
            "is_critical": is_critical,
            "photo_url": payload.photo_url,
            "notes": payload.notes,
        })
        if is_critical and payload.batch_id:
            await repo.freeze_batch(
                payload.batch_id,
                f"Incidente crítico ({payload.incident_type}): {payload.notes or 'sin detalle'}",
            )
            await repo.emit_outbox(
                "delivery.critical_incident",
                {"batchId": payload.batch_id, "incidentId": incident["id"], "type": payload.incident_type},
                f"incident:{incident['id']}",
            )
        elif not is_critical and payload.leg_id:
            await repo.update_leg(payload.leg_id, {"status": "rescheduled", "notes": payload.notes})
        return {"success": True, "data": incident}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/incidents")
async def list_incidents():
    """Lista incidencias de reparto recientes para Administración (#44, #50)."""
    try:
        repo = get_logistics_repo()
        return {"success": True, "data": await repo.list_incidents()}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/orders/{order_id}/authorized-receiver")
async def authorize_receiver(order_id: str, payload: AuthorizedReceiverDTO):
    """Autoriza a un tercero o mecánico para el chequeo presencial en entrega (#20)."""
    try:
        repo = get_logistics_repo()
        updated = await repo.set_authorized_receiver(order_id, payload.name.strip(), payload.dni.strip())
        return {"success": True, "data": updated}
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/batches/{batch_id}/override")
async def admin_override_batch(batch_id: str, payload: OverrideBatchDTO, user: dict = Depends(usuario_actual)):
    """Intervención manual de Administración sobre tandas congeladas o salidas (#48)."""
    if user.get("id"):
        supabase = get_supabase_admin_client()
        perfil = await asyncio.to_thread(supabase.table("profiles").select("role").eq("id", user["id"]).maybe_single().execute)
        if not perfil or not perfil.data or perfil.data.get("role") != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Solo Administración puede ejecutar override sobre tandas.",
            )
    try:
        repo = get_logistics_repo()
        updated = await repo.override_batch(batch_id, payload.status, payload.reason)
        await repo.emit_outbox(
            "batch.admin_override",
            {"batchId": batch_id, "status": payload.status, "reason": payload.reason},
            f"override:{batch_id}:{datetime.now(timezone.utc).isoformat()}",
        )
        return {"success": True, "data": updated}
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))
