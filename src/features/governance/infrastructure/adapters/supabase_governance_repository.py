"""Acceso a Supabase para gobierno, tarifario dinámico, auditoría, liquidaciones y métricas."""
from collections import Counter
from datetime import datetime, timezone
from typing import Optional
from uuid import uuid4

from supabase import Client
import asyncio


class SupabaseGovernanceRepository:
    def __init__(self, supabase: Client):
        self.supabase = supabase

    # ── Parámetros dinámicos (#51) ──
    async def list_settings(self) -> list[dict]:
        res = await asyncio.to_thread(self.supabase.table("operational_settings").select("*").order("key").execute)
        return res.data or []

    async def upsert_setting(self, key: str, value_json: dict, updated_by: Optional[str]) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        res = (
            await asyncio.to_thread(self.supabase.table("operational_settings")
            .upsert({
                "key": key,
                "value_json": value_json,
                "updated_by": updated_by,
                "updated_at": now,
            }).execute)
        )
        return res.data[0] if res and res.data else {"key": key, "value_json": value_json}

    async def list_tariffs(self) -> list[dict]:
        res = await asyncio.to_thread(self.supabase.table("intercity_tariffs").select("*").order("origin_city").execute)
        return res.data or []

    async def update_tariff(self, tariff_id: str, base_fare: float, per_kg: float, estimated_hours: int) -> dict:
        res = (
            await asyncio.to_thread(self.supabase.table("intercity_tariffs")
            .update({
                "base_fare": base_fare,
                "per_kg": per_kg,
                "estimated_hours": estimated_hours,
            })
            .eq("id", tariff_id).execute)
        )
        if not res or not res.data:
            raise ValueError("Arancel no encontrado.")
        return res.data[0]

    async def list_schedules(self) -> list[dict]:
        res = await asyncio.to_thread(self.supabase.table("logistics_schedules").select("*").order("city").execute)
        return res.data or []

    async def update_schedule(self, schedule_id: str, cutoff_time: str, dispatch_time: str, is_active: bool) -> dict:
        res = (
            await asyncio.to_thread(self.supabase.table("logistics_schedules")
            .update({
                "cutoff_time": cutoff_time,
                "dispatch_time": dispatch_time,
                "is_active": is_active,
            })
            .eq("id", schedule_id).execute)
        )
        if not res or not res.data:
            raise ValueError("Horario de corte no encontrado.")
        return res.data[0]

    # ── Auditoría y sanciones (#35, #50) ──
    async def list_audit_overview(self) -> dict:
        logs_res = await asyncio.to_thread(self.supabase.table("audit_logs").select("*").order("created_at", desc=True).limit(50).execute)
        incidents_res = await asyncio.to_thread(self.supabase.table("delivery_incidents").select("*").order("created_at", desc=True).limit(30).execute)
        temp_res = (
            await asyncio.to_thread(self.supabase.table("profiles")
            .select("id, full_name, city, created_at")
            .eq("is_temporary", True)
            .order("created_at", desc=True)
            .limit(30).execute)
        )
        return {
            "logs": logs_res.data or [],
            "incidents": incidents_res.data or [],
            "temporaryProfiles": temp_res.data or [],
        }

    async def create_audit_log(self, payload: dict) -> dict:
        res = await asyncio.to_thread(self.supabase.table("audit_logs").insert(payload).execute)
        if not res or not res.data:
            raise Exception("No se pudo registrar la auditoría.")
        return res.data[0]

    # ── Métricas operativas, financieras y demanda (#52, #53) ──
    async def get_metrics(self) -> dict:
        reqs = await asyncio.to_thread(self.supabase.table("parts_requests").select("id, status, origin_city, urgency_level").execute).data or []
        quotes = await asyncio.to_thread(self.supabase.table("vendor_quotes").select("id, status, total_amount, package_size").execute).data or []
        orders = await asyncio.to_thread(self.supabase.table("orders").select("id, status, total_amount, shipping_cost, delivery_city").execute).data or []
        items = await asyncio.to_thread(self.supabase.table("parts_request_items").select("part_name").limit(300).execute).data or []

        total_gmv = round(sum(float(o.get("total_amount") or 0) for o in orders if o.get("status") in ("paid", "delivered")), 2)
        total_shipping = round(sum(float(o.get("shipping_cost") or 0) for o in orders if o.get("status") in ("paid", "delivered")), 2)
        commission_3pct = round(total_gmv * 0.03, 2)

        by_city = Counter((r.get("origin_city") or "Sin ciudad") for r in reqs)
        top_parts = Counter((it.get("part_name") or "").strip() for it in items if it.get("part_name"))

        return {
            "requestsTotal": len(reqs),
            "quotesTotal": len(quotes),
            "ordersTotal": len(orders),
            "ordersPaidOrDelivered": sum(1 for o in orders if o.get("status") in ("paid", "delivered")),
            "gmvTotal": total_gmv,
            "shippingTotal": total_shipping,
            "estimatedCommission": commission_3pct,
            "oversizedQuotes": sum(1 for q in quotes if q.get("package_size") == "oversized"),
            "demandByCity": [{"city": k, "count": v} for k, v in by_city.most_common(10)],
            "topParts": [{"partName": k, "count": v} for k, v in top_parts.most_common(10)],
        }

    # ── Liquidaciones y conciliación (#38) ──
    async def list_settlements(self) -> list[dict]:
        res = await asyncio.to_thread(self.supabase.table("vendor_settlements").select("*").order("created_at", desc=True).limit(50).execute)
        return res.data or []

    async def generate_settlement(self, vendor_id: str, period_label: str, commission_pct: float = 3.0) -> dict:
        orders = (
            await asyncio.to_thread(self.supabase.table("orders")
            .select("id, total_amount, shipping_cost, vendor_quote_id")
            .eq("status", "delivered").execute)
            .data or []
        )
        quotes = (
            await asyncio.to_thread(self.supabase.table("vendor_quotes")
            .select("id, vendor_id")
            .eq("vendor_id", vendor_id).execute)
            .data or []
        )
        quote_ids = {q["id"] for q in quotes}
        matching = [o for o in orders if o.get("vendor_quote_id") in quote_ids]
        gross = round(sum(float(o.get("total_amount") or 0) for o in matching), 2)
        freight = round(sum(float(o.get("shipping_cost") or 0) for o in matching), 2)
        commission = round(max(0.0, gross - freight) * (commission_pct / 100.0), 2)
        net = round(max(0.0, gross - freight - commission), 2)

        row = {
            "id": str(uuid4()),
            "vendor_id": vendor_id,
            "period_label": period_label,
            "gross_amount": gross,
            "commission_amount": commission,
            "freight_deduction": freight,
            "net_amount": net,
            "orders_count": len(matching),
            "status": "pending",
        }
        res = await asyncio.to_thread(self.supabase.table("vendor_settlements").insert(row).execute)
        return res.data[0] if res and res.data else row
