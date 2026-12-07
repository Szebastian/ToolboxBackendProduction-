"""Acceso a Supabase para comprobantes, eventos y outbox."""
from datetime import datetime, timezone
from typing import Optional
from uuid import uuid4

from supabase import Client


class SupabasePaymentRepository:
    def __init__(self, supabase: Client):
        self.supabase = supabase

    # ── Órdenes y cotizaciones ──
    async def find_order(self, order_id: str) -> Optional[dict]:
        res = self.supabase.table("orders").select("*").eq("id", order_id).maybe_single().execute()
        if not res or not res.data:
            return None
        return res.data

    async def find_vendor_quote(self, quote_id: str) -> Optional[dict]:
        res = self.supabase.table("vendor_quotes").select("*").eq("id", quote_id).maybe_single().execute()
        if not res or not res.data:
            return None
        return res.data

    async def update_order(self, order_id: str, payload: dict) -> dict:
        res = self.supabase.table("orders").update(payload).eq("id", order_id).execute()
        if not res or not res.data:
            raise Exception(f"No se pudo actualizar la orden {order_id}.")
        return res.data[0]

    # ── Comprobantes ──
    async def create_proof(self, payload: dict) -> dict:
        res = self.supabase.table("payment_proofs").insert(payload).execute()
        if not res or not res.data:
            raise Exception("No se pudo registrar el comprobante.")
        return res.data[0]

    async def find_proof(self, proof_id: str) -> Optional[dict]:
        res = self.supabase.table("payment_proofs").select("*").eq("id", proof_id).maybe_single().execute()
        if not res or not res.data:
            return None
        return res.data

    async def update_proof(self, proof_id: str, payload: dict) -> dict:
        res = self.supabase.table("payment_proofs").update(payload).eq("id", proof_id).execute()
        if not res or not res.data:
            raise Exception(f"No se pudo actualizar el comprobante {proof_id}.")
        return res.data[0]

    async def list_pending(self) -> list[dict]:
        res = (
            self.supabase.table("payment_proofs")
            .select("*, orders(*)")
            .eq("status", "pending")
            .order("created_at")
            .execute()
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
                self.supabase.table("profiles")
                .select("id, full_name, email, phone")
                .in_("id", buyer_ids)
                .execute()
            )
            por_id = {p["id"]: p for p in (perfiles.data or [])}
            for p in proofs:
                order = p.get("orders") or {}
                p["buyer"] = por_id.get(order.get("buyer_id"))
        return proofs

    # ── Línea de tiempo ──
    async def add_event(self, order_id: str, event_type: str, actor_type: str,
                        actor_id: Optional[str], detail: Optional[dict] = None) -> None:
        self.supabase.table("order_events").insert({
            "order_id": order_id,
            "event_type": event_type,
            "actor_type": actor_type,
            "actor_id": actor_id,
            "detail": detail or {},
        }).execute()

    async def list_events(self, order_id: str) -> list[dict]:
        res = (
            self.supabase.table("order_events")
            .select("*")
            .eq("order_id", order_id)
            .order("created_at")
            .execute()
        )
        return res.data or []

    # ── Outbox (idempotente) ──
    async def emit_event(self, topic: str, payload: dict, idempotency_key: str) -> None:
        try:
            self.supabase.table("event_outbox").insert({
                "id": str(uuid4()),
                "topic": topic,
                "payload": payload,
                "idempotency_key": idempotency_key,
                "status": "pending",
                "available_at": datetime.now(timezone.utc).isoformat(),
            }).execute()
        except Exception:
            # Un evento repetido no debe romper la operación principal.
            pass

    # ── Reembolsos y saldos a favor (#46, #54) ──
    async def create_refund(self, payload: dict) -> dict:
        res = self.supabase.table("refund_requests").insert(payload).execute()
        if not res or not res.data:
            raise Exception("No se pudo registrar la solicitud de reembolso o saldo a favor.")
        return res.data[0]

    async def list_pending_refunds(self) -> list[dict]:
        res = (
            self.supabase.table("refund_requests")
            .select("*")
            .eq("status", "pending")
            .order("created_at")
            .execute()
        )
        return res.data or []

    async def find_refund(self, refund_id: str) -> Optional[dict]:
        res = self.supabase.table("refund_requests").select("*").eq("id", refund_id).maybe_single().execute()
        if not res or not res.data:
            return None
        return res.data

    async def update_refund(self, refund_id: str, payload: dict) -> dict:
        res = self.supabase.table("refund_requests").update(payload).eq("id", refund_id).execute()
        if not res or not res.data:
            raise Exception(f"No se pudo actualizar el reembolso {refund_id}.")
        return res.data[0]
