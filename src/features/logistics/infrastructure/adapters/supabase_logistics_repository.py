"""Acceso a Supabase para tandas de despacho, aranceles, 3 tramos e incidentes."""
from datetime import datetime, timezone
from typing import Optional
from uuid import uuid4

from supabase import Client
import asyncio


class SupabaseLogisticsRepository:
    def __init__(self, supabase: Client):
        self.supabase = supabase

    async def find_tariff(self, origin: str, destination: str) -> Optional[dict]:
        res = (
            await asyncio.to_thread(self.supabase.table("intercity_tariffs")
            .select("*")
            .eq("origin_city", origin)
            .eq("destination_city", destination)
            .eq("is_active", True)
            .order("effective_from", desc=True)
            .limit(1).execute)
        )
        if not res or not res.data:
            return None
        return res.data[0]

    async def find_batch(self, city: str, dispatch_date: str, window: str) -> Optional[dict]:
        res = (
            await asyncio.to_thread(self.supabase.table("dispatch_batches")
            .select("*")
            .eq("city", city)
            .eq("dispatch_date", dispatch_date)
            .eq("dispatch_window", window)
            .maybe_single().execute)
        )
        if not res or not res.data:
            return None
        return res.data

    async def create_batch(self, city: str, dispatch_date: str, window: str,
                           cutoff_at: str, capacity: int) -> dict:
        payload = {
            "city": city,
            "dispatch_date": dispatch_date,
            "dispatch_window": window,
            "cutoff_at": cutoff_at,
            "capacity": capacity,
            "status": "open",
        }
        res = await asyncio.to_thread(self.supabase.table("dispatch_batches").insert(payload).execute)
        if not res or not res.data:
            raise Exception("No se pudo crear la tanda de despacho.")
        return res.data[0]

    async def ensure_batch(self, city: str, dispatch_date: str, window: str,
                           cutoff_at: str, capacity: int = 20) -> dict:
        existing = await self.find_batch(city, dispatch_date, window)
        if existing:
            return existing
        return await self.create_batch(city, dispatch_date, window, cutoff_at, capacity)

    async def orders_in_batch(self, batch_id: str) -> int:
        res = (
            await asyncio.to_thread(self.supabase.table("orders")
            .select("id", count="exact")
            .eq("batch_id", batch_id).execute)
        )
        return int(res.count or 0) if res else 0

    async def list_batches(self, city: Optional[str] = None,
                           dispatch_date: Optional[str] = None) -> list[dict]:
        query = self.supabase.table("dispatch_batches").select("*")
        if city:
            query = query.eq("city", city)
        if dispatch_date:
            query = query.eq("dispatch_date", dispatch_date)
        res = await asyncio.to_thread(query.order("cutoff_at").execute)
        return res.data or []

    # ── Tramos e hoja de ruta (#39, #40, #41, #42, #43) ──
    async def ensure_order_legs(
        self,
        order_id: str,
        batch_id: Optional[str],
        origin_city: str,
        destination_city: str,
        courier_id: Optional[str] = None,
    ) -> list[dict]:
        existing = (
            await asyncio.to_thread(self.supabase.table("shipment_legs")
            .select("*")
            .eq("order_id", order_id)
            .order("leg_number").execute)
        )
        if existing and existing.data:
            return existing.data

        if origin_city.strip().lower() == destination_city.strip().lower():
            rows = [
                {
                    "id": str(uuid4()),
                    "order_id": order_id,
                    "batch_id": batch_id,
                    "leg_number": 1,
                    "leg_type": "origin_pickup",
                    "origin_city": origin_city,
                    "destination_city": origin_city,
                    "courier_id": courier_id,
                    "status": "pending",
                },
                {
                    "id": str(uuid4()),
                    "order_id": order_id,
                    "batch_id": batch_id,
                    "leg_number": 3,
                    "leg_type": "destination_delivery",
                    "origin_city": origin_city,
                    "destination_city": destination_city,
                    "courier_id": courier_id,
                    "status": "pending",
                },
            ]
        else:
            rows = [
                {
                    "id": str(uuid4()),
                    "order_id": order_id,
                    "batch_id": batch_id,
                    "leg_number": 1,
                    "leg_type": "origin_pickup",
                    "origin_city": origin_city,
                    "destination_city": origin_city,
                    "courier_id": courier_id,
                    "status": "pending",
                },
                {
                    "id": str(uuid4()),
                    "order_id": order_id,
                    "batch_id": batch_id,
                    "leg_number": 2,
                    "leg_type": "intercity_transit",
                    "origin_city": origin_city,
                    "destination_city": destination_city,
                    "courier_id": courier_id,
                    "status": "pending",
                },
                {
                    "id": str(uuid4()),
                    "order_id": order_id,
                    "batch_id": batch_id,
                    "leg_number": 3,
                    "leg_type": "destination_delivery",
                    "origin_city": destination_city,
                    "destination_city": destination_city,
                    "courier_id": courier_id,
                    "status": "pending",
                },
            ]
        res = await asyncio.to_thread(self.supabase.table("shipment_legs").insert(rows).execute)
        return res.data or []

    async def list_route_legs(
        self,
        courier_id: Optional[str] = None,
        batch_id: Optional[str] = None,
        status: Optional[str] = None,
        order_id: Optional[str] = None,
    ) -> list[dict]:
        query = (
            self.supabase.table("shipment_legs")
            .select("*, orders(id, total_amount, delivery_city, authorized_receiver_name, authorized_receiver_dni, status)")
            .order("created_at", desc=True)
            .order("leg_number")
        )
        if courier_id:
            query = query.eq("courier_id", courier_id)
        if batch_id:
            query = query.eq("batch_id", batch_id)
        if order_id:
            query = query.eq("order_id", order_id)
        if status:
            query = query.eq("status", status)
        res = await asyncio.to_thread(query.execute)
        legs = res.data or []
        for leg in legs:
            if isinstance(leg.get("orders"), list):
                leg["orders"] = leg["orders"][0] if leg["orders"] else None
        return legs

    async def find_leg(self, leg_id: str) -> Optional[dict]:
        res = await asyncio.to_thread(self.supabase.table("shipment_legs").select("*").eq("id", leg_id).maybe_single().execute)
        if not res or not res.data:
            return None
        return res.data

    async def update_leg(self, leg_id: str, updates: dict) -> dict:
        updates["updated_at"] = datetime.now(timezone.utc).isoformat()
        res = await asyncio.to_thread(self.supabase.table("shipment_legs").update(updates).eq("id", leg_id).execute)
        if not res or not res.data:
            raise ValueError("Tramo no encontrado.")
        return res.data[0]

    async def set_authorized_receiver(self, order_id: str, name: str, dni: str) -> dict:
        res = (
            await asyncio.to_thread(self.supabase.table("orders")
            .update({
                "authorized_receiver_name": name,
                "authorized_receiver_dni": dni,
            })
            .eq("id", order_id).execute)
        )
        if not res or not res.data:
            raise ValueError("Orden no encontrada.")
        return res.data[0]

    async def complete_order_delivery(self, order_id: str, photo_url: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        await asyncio.to_thread(self.supabase.table("orders").update({
            "delivery_photo_url": photo_url,
            "delivered_no_return_at": now,
            "status": "delivered",
        }).eq("id", order_id).execute)

    async def create_incident(self, payload: dict) -> dict:
        res = await asyncio.to_thread(self.supabase.table("delivery_incidents").insert(payload).execute)
        if not res or not res.data:
            raise Exception("No se pudo registrar el incidente.")
        return res.data[0]

    async def list_incidents(self) -> list[dict]:
        res = await asyncio.to_thread(self.supabase.table("delivery_incidents").select("*").order("created_at", desc=True).limit(50).execute)
        return res.data or []

    async def freeze_batch(self, batch_id: str, reason: str) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        res = (
            await asyncio.to_thread(self.supabase.table("dispatch_batches")
            .update({"status": "frozen", "frozen_at": now, "frozen_reason": reason})
            .eq("id", batch_id).execute)
        )
        await asyncio.to_thread(self.supabase.table("shipment_legs").update({
            "status": "frozen",
            "updated_at": now,
        }).eq("batch_id", batch_id).neq("status", "delivered").execute)
        return res.data[0] if res and res.data else {"id": batch_id, "status": "frozen"}

    async def override_batch(self, batch_id: str, new_status: str, reason: str) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        updates = {"status": new_status}
        if new_status != "frozen":
            updates["frozen_at"] = None
            updates["frozen_reason"] = None
        res = await asyncio.to_thread(self.supabase.table("dispatch_batches").update(updates).eq("id", batch_id).execute)
        if not res or not res.data:
            raise ValueError("Tanda no encontrada.")
        if new_status == "open":
            await asyncio.to_thread(self.supabase.table("shipment_legs").update({
                "status": "pending",
                "updated_at": now,
            }).eq("batch_id", batch_id).eq("status", "frozen").execute)
        return res.data[0]

    async def add_order_event(self, order_id: str, event_type: str, actor_type: str,
                              actor_id: Optional[str], detail: dict) -> None:
        try:
            await asyncio.to_thread(self.supabase.table("order_events").insert({
                "order_id": order_id,
                "event_type": event_type,
                "actor_type": actor_type,
                "actor_id": actor_id,
                "detail": detail,
            }).execute)
        except Exception:
            pass

    async def emit_outbox(self, topic: str, payload: dict, idempotency_key: str) -> None:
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
            pass
