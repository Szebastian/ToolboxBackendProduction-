import uuid
from datetime import datetime, timezone
from typing import Optional

from pydantic import BaseModel, Field

from src.features.logistics.domain.corridor import ORIGIN_CITY, is_corridor_city
from src.features.payments.infrastructure.adapters.supabase_payment_repository import (
    SupabasePaymentRepository,
)


class SubmitPaymentProofInputDTO(BaseModel):
    order_id: str = Field(..., alias="orderId")
    proof_url: str = Field(..., alias="proofUrl")
    amount: float = Field(..., gt=0)
    reference: Optional[str] = None
    transferred_at: Optional[datetime] = Field(None, alias="transferredAt")
    delivery_city: Optional[str] = Field("Trelew", alias="deliveryCity")
    uploaded_by: Optional[str] = Field(None, alias="uploadedBy")

    class Config:
        populate_by_name = True


class SubmitPaymentProofUseCase:
    """Registra el comprobante de transferencia y calcula el arancel del tramo.

    El monto nunca se confía al cliente: se recalcula la cotización original más
    el arancel interurbano vigente y se exige que el comprobante lo cubra.
    """

    def __init__(self, payments: SupabasePaymentRepository, logistics_repo):
        self.payments = payments
        self.logistics = logistics_repo

    async def execute(self, dto: SubmitPaymentProofInputDTO) -> dict:
        order = await self.payments.find_order(dto.order_id)
        if not order:
            raise ValueError("La orden no existe.")
        if dto.uploaded_by and order.get("buyer_id") and dto.uploaded_by != order["buyer_id"]:
            raise ValueError("El comprobante debe cargarlo el comprador de la orden.")
        if order.get("payment_verified_at"):
            raise ValueError("La orden ya tiene el pago acreditado.")
        if order.get("status") != "pending_payment":
            raise ValueError(f"La orden no admite comprobantes (estado: {order.get('status')}).")

        city = (dto.delivery_city or ORIGIN_CITY).strip()
        if not is_corridor_city(city):
            raise ValueError("La ciudad de entrega debe ser Trelew, Puerto Madryn o Comodoro Rivadavia.")

        quote = await self.payments.find_vendor_quote(order.get("vendor_quote_id") or "")
        if not quote:
            raise ValueError("No se encontró la cotización que originó la orden.")

        base_total = float(quote["total_amount"])
        shipping_cost = await self._shipping_cost(city)
        total = round(base_total + shipping_cost, 2)

        if float(dto.amount) + 0.5 < total:
            raise ValueError(
                f"El comprobante es por $ {float(dto.amount):,.2f} y el total a transferir "
                f"es $ {total:,.2f} (repuesto $ {base_total:,.2f} + arancel $ {shipping_cost:,.2f})."
            )

        proof_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc).isoformat()
        proof = await self.payments.create_proof({
            "id": proof_id,
            "order_id": dto.order_id,
            "uploaded_by": dto.uploaded_by,
            "proof_url": dto.proof_url,
            "amount": float(dto.amount),
            "reference": dto.reference,
            "transferred_at": dto.transferred_at.isoformat() if dto.transferred_at else now,
            "status": "pending",
        })

        # Reflejar el arancel en la orden de forma idempotente (no acumula).
        await self.payments.update_order(dto.order_id, {
            "shipping_cost": shipping_cost,
            "total_amount": total,
            "delivery_city": city,
        })

        detail = {
            "proofId": proof_id,
            "amount": float(dto.amount),
            "reference": dto.reference,
            "deliveryCity": city,
            "shippingCost": shipping_cost,
            "total": total,
        }
        await self.payments.add_event(dto.order_id, "proof_submitted", "buyer", dto.uploaded_by, detail)
        await self.payments.emit_event(
            "payment.proof_submitted",
            {"orderId": dto.order_id, **detail},
            f"payment.proof_submitted:{proof_id}",
        )
        return proof

    async def _shipping_cost(self, city: str) -> float:
        if city == ORIGIN_CITY:
            return 0.0
        tariff = await self.logistics.find_tariff(ORIGIN_CITY, city)
        if not tariff:
            raise ValueError(f"No hay arancel configurado para el tramo {ORIGIN_CITY} → {city}.")
        # Peso base declarado: 1 kg. El repuestero puede ajustarlo con la alerta de volumen.
        return round(float(tariff["base_fare"]) + float(tariff["per_kg"]) * 1.0, 2)
