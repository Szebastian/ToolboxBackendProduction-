from datetime import datetime, timezone
from typing import Optional
from uuid import uuid4

from fastapi import Depends, APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from src.features.payments.application.submit_payment_proof_use_case import (
    SubmitPaymentProofInputDTO,
    SubmitPaymentProofUseCase,
)
from src.features.payments.application.verify_payment_use_case import (
    VerifyPaymentInputDTO,
    VerifyPaymentUseCase,
)
from src.features.payments.infrastructure.adapters.supabase_payment_repository import (
    SupabasePaymentRepository,
)
from src.features.logistics.infrastructure.adapters.supabase_logistics_repository import (
    SupabaseLogisticsRepository,
)
from src.shared_kernel.infrastructure.database.supabase_client import get_supabase_admin_client
from src.shared_kernel.infrastructure.security.auth_dependency import usuario_actual
import asyncio

router = APIRouter(
    dependencies=[Depends(usuario_actual)], prefix="/payments", tags=["Payments"])


def get_repos():
    supabase = get_supabase_admin_client()
    return SupabasePaymentRepository(supabase), SupabaseLogisticsRepository(supabase)


@router.post("/proofs", status_code=status.HTTP_201_CREATED)
async def submit_proof(payload: SubmitPaymentProofInputDTO, user: dict = Depends(usuario_actual)):
    """El comprador sube el comprobante de transferencia de una orden."""
    if not payload.uploaded_by and user.get("id"):
        payload.uploaded_by = user["id"]
    try:
        payments, logistics = get_repos()
        use_case = SubmitPaymentProofUseCase(payments, logistics)
        proof = await use_case.execute(payload)
        return {"success": True, "data": proof}
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/proofs/pending")
async def list_pending_proofs():
    """Bandeja del administrador: comprobantes esperando verificación."""
    try:
        payments, _ = get_repos()
        return {"success": True, "data": await payments.list_pending()}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/notifications")
async def list_buyer_notifications(buyerId: str = Query(..., alias="buyerId")):
    """Notificaciones in-app del comprador (event_outbox): pago acreditado con
    la tanda de la mañana/tarde y rechazos de comprobante."""
    try:
        payments, _ = get_repos()
        return {"success": True, "data": await payments.list_notifications(buyerId)}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/proofs/{proof_id}/verify")
async def verify_proof(proof_id: str, payload: VerifyPaymentInputDTO, user: dict = Depends(usuario_actual)):
    """Acredita o rechaza un comprobante. Al acreditar asigna la próxima tanda."""
    if payload.admin_id is None and user.get("id"):
        payload.admin_id = user["id"]
    if user.get("id"):
        supabase = get_supabase_admin_client()
        perfil = await asyncio.to_thread(supabase.table("profiles").select("role").eq("id", user["id"]).maybe_single().execute)
        if not perfil or not perfil.data or perfil.data.get("role") != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Sólo un administrador puede verificar transferencias.",
            )
    try:
        payments, logistics = get_repos()
        use_case = VerifyPaymentUseCase(payments, logistics)
        result = await use_case.execute(proof_id, payload)
        return {"success": True, "data": result}
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/orders/{order_id}/timeline")
async def order_timeline(order_id: str):
    """Línea de tiempo interna de la orden (comprobante, acreditación, tanda)."""
    try:
        payments, _ = get_repos()
        events = await payments.list_events(order_id)
        return {"success": True, "data": events}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


class CreateRefundDTO(BaseModel):
    order_id: str = Field(..., alias="orderId")
    buyer_id: Optional[str] = Field(None, alias="buyerId")
    resolution_type: str = Field(..., alias="resolutionType", pattern="^(refund_transfer|store_credit)$")
    reason: str = Field(..., pattern="^(stock_break|no_offers|overpayment|discrepancy|cancelled)$")
    amount: float = Field(..., gt=0)
    notes: Optional[str] = None

    class Config:
        populate_by_name = True


class ResolveRefundDTO(BaseModel):
    status: str = Field(..., pattern="^(approved|rejected|completed)$")
    proof_url: Optional[str] = Field(None, alias="proofUrl")
    notes: Optional[str] = None

    class Config:
        populate_by_name = True


@router.post("/refunds", status_code=status.HTTP_201_CREATED)
async def create_refund_request(payload: CreateRefundDTO, user: dict = Depends(usuario_actual)):
    """Crea una solicitud de reembolso por transferencia o saldo a favor (#46, #54)."""
    try:
        payments, _ = get_repos()
        refund = await payments.create_refund({
            "id": str(uuid4()),
            "order_id": payload.order_id,
            "buyer_id": payload.buyer_id or user.get("id"),
            "resolution_type": payload.resolution_type,
            "reason": payload.reason,
            "amount": payload.amount,
            "notes": payload.notes,
            "status": "pending",
        })
        await payments.add_event(
            payload.order_id,
            "refund_requested",
            "system",
            user.get("id"),
            {"refundId": refund["id"], "resolutionType": payload.resolution_type, "amount": payload.amount, "reason": payload.reason},
        )
        return {"success": True, "data": refund}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.get("/refunds/pending")
async def list_pending_refunds():
    """Bandeja del administrador: reembolsos y saldos a favor pendientes (#46)."""
    try:
        payments, _ = get_repos()
        return {"success": True, "data": await payments.list_pending_refunds()}
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


@router.post("/refunds/{refund_id}/resolve")
async def resolve_refund(refund_id: str, payload: ResolveRefundDTO, user: dict = Depends(usuario_actual)):
    """Aprueba, completa con comprobante o rechaza un reembolso / saldo a favor (#46, #54)."""
    if user.get("id"):
        supabase = get_supabase_admin_client()
        perfil = await asyncio.to_thread(supabase.table("profiles").select("role").eq("id", user["id"]).maybe_single().execute)
        if not perfil or not perfil.data or perfil.data.get("role") != "admin":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Solo Administración puede resolver reembolsos y saldos a favor.",
            )
    try:
        payments, _ = get_repos()
        existing = await payments.find_refund(refund_id)
        if not existing:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Solicitud de reembolso no encontrada.")
        now = datetime.now(timezone.utc).isoformat()
        updated = await payments.update_refund(refund_id, {
            "status": payload.status,
            "proof_url": payload.proof_url,
            "notes": payload.notes or existing.get("notes"),
            "resolved_by": user.get("id"),
            "resolved_at": now,
        })
        await payments.add_event(
            existing["order_id"],
            f"refund_{payload.status}",
            "admin",
            user.get("id"),
            {"refundId": refund_id, "amount": float(existing["amount"]), "resolutionType": existing["resolution_type"]},
        )
        await payments.emit_event(
            f"refund.{payload.status}",
            {"refundId": refund_id, "orderId": existing["order_id"], "amount": float(existing["amount"])},
            f"refund.{payload.status}:{refund_id}",
        )
        return {"success": True, "data": updated}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))
