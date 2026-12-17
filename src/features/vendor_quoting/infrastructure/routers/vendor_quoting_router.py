from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from src.features.catalog.infrastructure.adapters.supabase_catalog_repository import SupabaseCatalogRepository
from src.features.vendor_quoting.application.submit_fast_quote_use_case import (
    SubmitFastQuoteUseCase,
    SubmitQuoteInputDTO,
)
from src.features.vendor_quoting.infrastructure.adapters.supabase_vendor_quote_repository import (
    SupabaseVendorQuoteRepository,
)
from src.shared_kernel.domain.anti_bypass import assert_clean_text
from src.shared_kernel.infrastructure.database.supabase_client import get_supabase_admin_client
from src.shared_kernel.infrastructure.security.auth_dependency import usuario_actual
import asyncio

router = APIRouter(
    dependencies=[Depends(usuario_actual)], prefix="/quotes", tags=["Vendor Quotes"]
)


def get_vendor_quote_repo() -> SupabaseVendorQuoteRepository:
    return SupabaseVendorQuoteRepository(get_supabase_admin_client())


class UpdateQuoteDTO(BaseModel):
    total_amount: Optional[float] = Field(None, alias="totalAmount", gt=0)
    validity_hours: Optional[int] = Field(None, alias="validityHours", ge=1, le=168)
    notes: Optional[str] = None
    package_size: Optional[str] = Field(None, alias="packageSize", pattern="^(standard|oversized)$")
    oversized_surcharge: Optional[float] = Field(None, alias="oversizedSurcharge", ge=0)

    class Config:
        populate_by_name = True


class StockIssueDTO(BaseModel):
    notes: str = Field(..., min_length=3, max_length=300)


@router.post("/", status_code=status.HTTP_201_CREATED)
async def submit_quote(payload: SubmitQuoteInputDTO):
    try:
        supabase = get_supabase_admin_client()
        quote_repo = SupabaseVendorQuoteRepository(supabase)
        catalog_repo = SupabaseCatalogRepository(supabase)
        use_case = SubmitFastQuoteUseCase(quote_repo, catalog_repo)
        quote = await use_case.execute(payload)
        return {"success": True, "data": quote}
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


def _public_quote(q) -> dict:
    """Proyección pública explícita: ni siquiera se serializa vendor_id."""
    return {
        "id": q.id,
        "parts_request_id": q.parts_request_id,
        "total_amount": q.total_amount,
        "currency": q.currency,
        "validity_hours": q.validity_hours,
        "expires_at": q.expires_at,
        "is_expired": q.is_expired(),
        "status": q.status,
        "notes": q.notes,
        "item_photo_url": q.item_photo_url,
        "part_brand": q.part_brand,
        "item_condition": q.item_condition,
        "package_size": q.package_size,
        "oversized_surcharge": q.oversized_surcharge,
        "branch_city": q.branch_city,
        "created_at": q.created_at,
    }


@router.get("/request/{request_id}")
async def list_quotes_by_request(
    request_id: str,
    include_expired: bool = Query(default=False, alias="includeExpired"),
):
    try:
        repo = get_vendor_quote_repo()
        quotes = await repo.find_by_request_id(request_id)
        if not include_expired:
            quotes = [q for q in quotes if not q.is_expired()]
        return {"success": True, "data": [_public_quote(q) for q in quotes]}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/customer/{customer_id}")
async def list_quotes_by_customer(
    customer_id: str,
    include_expired: bool = Query(default=False, alias="includeExpired"),
):
    """Cotizaciones de todos los pedidos del comprador en una sola llamada."""
    try:
        repo = get_vendor_quote_repo()
        quotes = await repo.find_by_customer(customer_id)
        if not include_expired:
            # Una cotización aceptada no "vence": es la base de una orden viva
            # y el comprador necesita su historial aunque haya pasado el plazo.
            quotes = [q for q in quotes if not q.is_expired() or q.status == "ACCEPTED"]
        return {"success": True, "data": [_public_quote(q) for q in quotes]}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


async def _nombres_de_pieza(quotes) -> dict:
    """Nombre de la pieza cotizada por solicitud (solo el ítem: sin datos del comprador)."""
    ids = sorted({q.parts_request_id for q in quotes})
    if not ids:
        return {}
    try:
        supabase = get_supabase_admin_client()
        res = (
            await asyncio.to_thread(supabase.table("parts_request_items")
            .select("parts_request_id, part_name")
            .in_("parts_request_id", ids).execute)
        )
        nombres: dict = {}
        for row in res.data or []:
            nombres.setdefault(row.get("parts_request_id"), row.get("part_name"))
        return nombres
    except Exception:
        # Sin la tabla disponible el panel degrada a mostrar solo la marca.
        return {}


@router.get("/vendor/{vendor_id}")
async def list_quotes_by_vendor(vendor_id: str):
    """Cotizaciones del local: incluye part_name para mostrar pieza + marca en el panel."""
    try:
        repo = get_vendor_quote_repo()
        quotes = await repo.find_by_vendor_id(vendor_id)
        nombres = await _nombres_de_pieza(quotes)
        data = []
        for q in quotes:
            item = dict(q.__dict__)
            item["part_name"] = nombres.get(q.parts_request_id)
            data.append(item)
        return {"success": True, "data": data}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.patch("/{quote_id}")
async def update_quote_before_acceptance(quote_id: str, payload: UpdateQuoteDTO):
    """Actualiza precio, TTL o condición de bulto antes de la aceptación (#34, #37)."""
    updates: dict = {}
    if payload.total_amount is not None:
        updates["total_amount"] = payload.total_amount
    if payload.validity_hours is not None:
        updates["validity_hours"] = payload.validity_hours
        updates["expires_at"] = (datetime.now(timezone.utc) + timedelta(hours=payload.validity_hours)).isoformat()
    if payload.notes is not None:
        assert_clean_text(payload.notes, "detalle de la cotización")
        updates["notes"] = payload.notes
    if payload.package_size is not None:
        updates["package_size"] = payload.package_size
        if payload.package_size == "standard":
            updates["oversized_surcharge"] = 0.0
    if payload.oversized_surcharge is not None:
        updates["oversized_surcharge"] = payload.oversized_surcharge
    if not updates:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No hay campos para actualizar.")
    try:
        repo = get_vendor_quote_repo()
        updated = await repo.update_quote(quote_id, updates)
        return {"success": True, "data": updated}
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/{quote_id}/confirm-prep")
async def confirm_preparation(quote_id: str):
    """El repuestero confirma disponibilidad física y preparación tras acreditar pago (#36)."""
    try:
        repo = get_vendor_quote_repo()
        return {"success": True, "data": await repo.confirm_preparation(quote_id)}
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/{quote_id}/report-stock-issue")
async def report_stock_issue(quote_id: str, payload: StockIssueDTO):
    """Informa quiebre de stock post-pago para disparar reposición o reembolso (#36, #54)."""
    try:
        assert_clean_text(payload.notes, "motivo de quiebre de stock")
        repo = get_vendor_quote_repo()
        return {"success": True, "data": await repo.report_stock_issue(quote_id, payload.notes)}
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))
