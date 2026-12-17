"""Acceso a Supabase para comprobantes, eventos y outbox."""
from datetime import datetime, timezone
from typing import Optional
from uuid import uuid4

from supabase import Client
import asyncio


class SupabasePaymentRepository:
    def __init__(self, supabase: Client):
        self.supabase = supabase

    # ── Órdenes y cotizaciones ──
    async def find_order(self, order_id: str) -> Optional[dict]:
        res = await asyncio.to_thread(self.supabase.table("orders").select("*").eq("id", order_id).maybe_single().execute)
        if not res or not res.data:
            return None
        return res.data

    async def find_vendor_quote(self, quote_id: str) -> Optional[dict]:
        res = await asyncio.to_thread(self.supabase.table("vendor_quotes").select("*").eq("id", quote_id).maybe_single().execute)
        if not res or not res.data:
            return None
        return res.data

    async def update_order(self, order_id: str, payload: dict) -> dict:
        res = await asyncio.to_thread(self.supabase.table("orders").update(payload).eq("id", order_id).execute)
        if not res or not res.data:
            raise Exception(f"No se pudo actualizar la orden {order_id}.")
        return res.data[0]

    # ── Comprobantes ──
    async def create_proof(self, payload: dict) -> dict:
        res = await asyncio.to_thread(self.supabase.table("payment_proofs").insert(payload).execute)
        if not res or not res.data:
            raise Exception("No se pudo registrar el comprobante.")
        return res.data[0]

    async def find_proof(self, proof_id: str) -> Optional[dict]:
        res = await asyncio.to_thread(self.supabase.table("payment_proofs").select("*").eq("id", proof_id).maybe_single().execute)
        if not res or not res.data:
            return None
        return res.data

    async def update_proof(self, proof_id: str, payload: dict) -> dict:
        res = await asyncio.to_thread(self.supabase.table("payment_proofs").update(payload).eq("id", proof_id).execute)
        if not res or not res.data:
            raise Exception(f"No se pudo actualizar el comprobante {proof_id}.")
        return res.data[0]

    async def list_pending(self) -> list[dict]:
        res = (
            await asyncio.to_thread(self.supabase.table("payment_proofs")
            .select("*, orders(*)")
            .eq("status", "pending")
            # Más recientes primero: lo que acaba de cargar el comprador es lo
            # que el administrador tiene que ver arriba de todo.
            .order("created_at", desc=True).execute)
        )
        proofs = res.data or []
        # PostgREST devuelve el embed como objeto (muchos-a-uno); normalizamos por las dudas.
        for p in proofs:
            if isinstance(p.get("orders"), list):
                p["orders"] = p["orders"][0] if p["orders"] else None
        buyer_ids = sorted({
            p["orders"]["buyer_id"]
            for p in proofs
            if p.get("orders") and p["orders"].get("buyer_id")
        })
        if buyer_ids:
            perfiles = (
                await asyncio.to_thread(self.supabase.table("profiles")
                .select("id, full_name, email, phone")
                .in_("id", buyer_ids).execute)
            )
            por_id = {p["id"]: p for p in (perfiles.data or [])}
            for p in proofs:
                order = p.get("orders") or {}
                p["buyer"] = por_id.get(order.get("buyer_id"))
        await self._adjuntar_producto(proofs)
        return proofs

    async def _adjuntar_producto(self, proofs: list[dict]) -> None:
        """Suma QUÉ se vendió a cada comprobante: ítems de la solicitud,
        vehículo, cotización aceptada, local que cotizó y fotos del producto.
        La bandeja del admin necesita ver el producto, no sólo el monto.
        Si falta alguna tabla la bandeja degrada a los datos básicos."""
        if not proofs:
            return
        orders = [p.get("orders") or {} for p in proofs]
        request_ids = sorted({o.get("parts_request_id") for o in orders if o.get("parts_request_id")})
        quote_ids = sorted({o.get("vendor_quote_id") for o in orders if o.get("vendor_quote_id")})

        solicitudes: dict[str, dict] = {}
        if request_ids:
            try:
                res = (
                    await asyncio.to_thread(self.supabase.table("parts_requests")
                    .select(
                        "id, vehicle_id, urgency_level, "
                        "parts_request_items(part_name, part_number, quantity, "
                        "description, sample_photo_url)"
                    )
                    .in_("id", request_ids).execute)
                )
                solicitudes = {r["id"]: r for r in (res.data or [])}
            except Exception:
                solicitudes = {}

        cotizaciones: dict[str, dict] = {}
        if quote_ids:
            try:
                res = (
                    await asyncio.to_thread(self.supabase.table("vendor_quotes")
                    .select(
                        "id, vendor_id, total_amount, currency, status, part_brand, "
                        "item_condition, package_size, oversized_surcharge, "
                        "item_photo_url, notes, created_at"
                    )
                    .in_("id", quote_ids).execute)
                )
                cotizaciones = {q["id"]: q for q in (res.data or [])}
            except Exception:
                cotizaciones = {}

        vehicle_ids = sorted({
            s.get("vehicle_id") for s in solicitudes.values() if s.get("vehicle_id")
        })
        vehiculos: dict[str, dict] = {}
        if vehicle_ids:
            try:
                res = (
                    await asyncio.to_thread(self.supabase.table("vehicles")
                    .select("id, brand, model, year")
                    .in_("id", vehicle_ids).execute)
                )
                vehiculos = {v["id"]: v for v in (res.data or [])}
            except Exception:
                vehiculos = {}

        vendor_ids = sorted({
            q.get("vendor_id") for q in cotizaciones.values() if q.get("vendor_id")
        })
        locales: dict[str, dict] = {}
        if vendor_ids:
            try:
                # vendor_quotes.vendor_id guarda el dueño (users.id), no el id
                # de la fila en stores: se busca por owner_id como hace la cola.
                res = (
                    await asyncio.to_thread(self.supabase.table("stores")
                    .select("owner_id, name, city")
                    .in_("owner_id", vendor_ids).execute)
                )
                locales = {s["owner_id"]: s for s in (res.data or [])}
            except Exception:
                locales = {}

        for p in proofs:
            order = p.get("orders") or {}
            solicitud = solicitudes.get(order.get("parts_request_id"))
            if solicitud:
                vid = solicitud.get("vehicle_id")
                solicitud = dict(solicitud)
                solicitud["vehicle"] = vehiculos.get(vid) if vid else None
            p["request"] = solicitud
            cotizacion = cotizaciones.get(order.get("vendor_quote_id"))
            if cotizacion:
                cotizacion = dict(cotizacion)
                vendor_id = cotizacion.pop("vendor_id", None)
                cotizacion["store"] = locales.get(vendor_id) if vendor_id else None
            p["quote"] = cotizacion

    # ── Línea de tiempo ──
    async def add_event(self, order_id: str, event_type: str, actor_type: str,
                        actor_id: Optional[str], detail: Optional[dict] = None) -> None:
        await asyncio.to_thread(self.supabase.table("order_events").insert({
            "order_id": order_id,
            "event_type": event_type,
            "actor_type": actor_type,
            "actor_id": actor_id,
            "detail": detail or {},
        }).execute)

    async def list_events(self, order_id: str) -> list[dict]:
        res = (
            await asyncio.to_thread(self.supabase.table("order_events")
            .select("*")
            .eq("order_id", order_id)
            .order("created_at").execute)
        )
        return res.data or []

    # ── Outbox (idempotente) ──
    async def emit_event(self, topic: str, payload: dict, idempotency_key: str) -> None:
        try:
            await asyncio.to_thread(self.supabase.table("event_outbox").insert({
                "id": str(uuid4()),
                "topic": topic,
                "payload": payload,
                "idempotency_key": idempotency_key,
                "status": "pending",
                "available_at": datetime.now(timezone.utc).isoformat(),
            }).execute)
        except Exception:
            # Un evento repetido no debe romper la operación principal.
            pass

    async def list_notifications(self, buyer_id: str) -> list[dict]:
        """Notificaciones in-app del comprador: lee el outbox (el rol servicio
        sí pasa RLS) y se queda con las que apuntan a este comprador."""
        if not buyer_id:
            return []
        try:
            res = (
                await asyncio.to_thread(self.supabase.table("event_outbox")
                .select("id, topic, payload, created_at")
                .in_("topic", ["payment.verified", "payment.rejected"])
                .order("created_at", desc=True)
                .limit(50).execute)
            )
        except Exception:
            return []
        rows = []
        for r in (res.data or []):
            payload = r.get("payload") or {}
            if payload.get("buyerId") == buyer_id:
                rows.append(r)
        return rows

    # ── Reembolsos y saldos a favor (#46, #54) ──
    async def create_refund(self, payload: dict) -> dict:
        res = await asyncio.to_thread(self.supabase.table("refund_requests").insert(payload).execute)
        if not res or not res.data:
            raise Exception("No se pudo registrar la solicitud de reembolso o saldo a favor.")
        return res.data[0]

    async def list_pending_refunds(self) -> list[dict]:
        res = (
            await asyncio.to_thread(self.supabase.table("refund_requests")
            .select("*")
            .eq("status", "pending")
            .order("created_at").execute)
        )
        return res.data or []

    async def find_refund(self, refund_id: str) -> Optional[dict]:
        res = await asyncio.to_thread(self.supabase.table("refund_requests").select("*").eq("id", refund_id).maybe_single().execute)
        if not res or not res.data:
            return None
        return res.data

    async def update_refund(self, refund_id: str, payload: dict) -> dict:
        res = await asyncio.to_thread(self.supabase.table("refund_requests").update(payload).eq("id", refund_id).execute)
        if not res or not res.data:
            raise Exception(f"No se pudo actualizar el reembolso {refund_id}.")
        return res.data[0]
