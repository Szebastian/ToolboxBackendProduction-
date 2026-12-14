from datetime import datetime, timezone
from typing import Optional

from pydantic import BaseModel, Field

from src.features.logistics.application.assign_batch import assign_next_batch
from src.features.logistics.domain.corridor import ORIGIN_CITY
from src.features.payments.infrastructure.adapters.supabase_payment_repository import (
    SupabasePaymentRepository,
)


class VerifyPaymentInputDTO(BaseModel):
    approved: bool = True
    reason: Optional[str] = None
    admin_id: Optional[str] = Field(None, alias="adminId")

    class Config:
        populate_by_name = True


class VerifyPaymentUseCase:
    """Aprueba o rechaza un comprobante y asigna la tanda cuando se acredita."""

    def __init__(self, payments: SupabasePaymentRepository, logistics_repo):
        self.payments = payments
        self.logistics = logistics_repo

    async def execute(self, proof_id: str, dto: VerifyPaymentInputDTO) -> dict:
        proof = await self.payments.find_proof(proof_id)
        if not proof:
            raise ValueError("El comprobante no existe.")
        if proof.get("status") != "pending":
            raise ValueError(f"El comprobante ya fue revisado (estado: {proof.get('status')}).")

        order = await self.payments.find_order(proof["order_id"])
        if not order:
            raise ValueError("La orden del comprobante no existe.")

        now = datetime.now(timezone.utc).isoformat()

        if not dto.approved:
            reason = (dto.reason or "").strip()
            if not reason:
                raise ValueError("Indicá el motivo del rechazo para que quede auditado.")
            updated = await self.payments.update_proof(proof_id, {
                "status": "rejected",
                "rejection_reason": reason,
                "verified_by": dto.admin_id,
                "verified_at": now,
            })
            detail = {"proofId": proof_id, "reason": reason, "amount": float(proof["amount"]),
                      "buyerId": order.get("buyer_id")}
            await self.payments.add_event(order["id"], "payment_rejected", "admin", dto.admin_id, detail)
            await self.payments.emit_event(
                "payment.rejected", {"orderId": order["id"], **detail},
                f"payment.rejected:{proof_id}",
            )
            return {"proof": updated, "order": order, "batch": None}

        # Aprobado: acreditar y asignar tanda.
        city = order.get("delivery_city") or ORIGIN_CITY
        batch = await assign_next_batch(self.logistics, city)
        updated = await self.payments.update_proof(proof_id, {
            "status": "verified",
            "verified_by": dto.admin_id,
            "verified_at": now,
        })
        updated_order = await self.payments.update_order(order["id"], {
            "status": "paid",
            "paid_at": now,
            "paid_by_type": "customer",
            "paid_by_user_id": order.get("buyer_id"),
            "payment_verified_at": now,
            "payment_verified_by": dto.admin_id,
            "batch_id": batch["id"],
        })

        detail = {
            "proofId": proof_id,
            "amount": float(proof["amount"]),
            "batchId": batch["id"],
            "city": batch["city"],
            "window": batch["dispatch_window"],
            "cutoffAt": batch["cutoff_at"],
            "dispatchAt": batch["cutoff"]["dispatchAt"],
            # El comprador filtra sus notificaciones por este id (event_outbox).
            "buyerId": order.get("buyer_id"),
        }
        await self.payments.add_event(order["id"], "payment_verified", "admin", dto.admin_id, detail)
        await self.payments.emit_event(
            "payment.verified", {"orderId": order["id"], **detail},
            f"payment.verified:{proof_id}",
        )
        # Genera los tramos de la hoja de ruta (local o 3 tramos interurbanos).
        try:
            await self.logistics.ensure_order_legs(
                order_id=order["id"],
                batch_id=batch["id"],
                origin_city=ORIGIN_CITY,
                destination_city=city,
            )
        except Exception:
            pass
        return {"proof": updated, "order": updated_order, "batch": batch}
