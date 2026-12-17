from datetime import datetime, timezone
from typing import List, Optional
from uuid import uuid4
import asyncio

from supabase import Client

from src.features.parts_request.domain.parts_request import PartsRequest, RequestItem
from src.features.parts_request.domain.ports.parts_request_repository_port import IPartsRequestRepository

_MVP_REQ_COLS = (
    "origin_city", "current_broadcast_wave", "mechanic_id",
    "payer_id", "receiver_id", "draft_payload",
)
_MVP_ITEM_COLS = ("position_side", "variant_spec", "mounting_note")


def _map_item(i: dict) -> RequestItem:
    return RequestItem(
        id=i["id"],
        part_name=i["part_name"],
        quantity=i["quantity"],
        part_number=i.get("part_number"),
        description=i.get("description"),
        sample_photo_url=i.get("sample_photo_url"),
        is_technical_specified=i.get("is_technical_specified", False),
        position_side=i.get("position_side"),
        variant_spec=i.get("variant_spec"),
        mounting_note=i.get("mounting_note"),
    )


def _map_request(r: dict) -> PartsRequest:
    items = [_map_item(i) for i in r.get("parts_request_items", [])]
    return PartsRequest(
        id=r["id"],
        customer_id=r["customer_id"],
        vehicle_id=r["vehicle_id"],
        status=r["status"],
        is_delegated=r["is_delegated"],
        urgency_level=r.get("urgency_level") or "STANDARD",
        origin_city=r.get("origin_city"),
        current_broadcast_wave=int(r.get("current_broadcast_wave") or 1),
        mechanic_id=r.get("mechanic_id"),
        payer_id=r.get("payer_id"),
        receiver_id=r.get("receiver_id"),
        draft_payload=r.get("draft_payload"),
        items=items,
        created_at=datetime.fromisoformat(r["created_at"]),
    )


class SupabasePartsRequestRepository(IPartsRequestRepository):
    def __init__(self, supabase: Client):
        self.supabase = supabase

    async def create(self, request: PartsRequest) -> None:
        req_payload = {
            "id": request.id,
            "customer_id": request.customer_id,
            "vehicle_id": request.vehicle_id,
            "status": request.status,
            "is_delegated": request.is_delegated,
            "urgency_level": request.urgency_level,
            "origin_city": request.origin_city,
            "current_broadcast_wave": request.current_broadcast_wave,
            "mechanic_id": request.mechanic_id,
            "payer_id": request.payer_id,
            "receiver_id": request.receiver_id,
            "draft_payload": request.draft_payload,
        }
        try:
            await asyncio.to_thread(self.supabase.table("parts_requests").insert(req_payload).execute)
        except Exception as exc:
            if not any(col in str(exc) for col in _MVP_REQ_COLS):
                raise
            base_payload = {k: v for k, v in req_payload.items() if k not in _MVP_REQ_COLS}
            await asyncio.to_thread(self.supabase.table("parts_requests").insert(base_payload).execute)

        if request.items:
            items_payload = [
                {
                    "id": item.id,
                    "parts_request_id": request.id,
                    "part_name": item.part_name,
                    "part_number": item.part_number,
                    "description": item.description,
                    "quantity": item.quantity,
                    "sample_photo_url": item.sample_photo_url,
                    "is_technical_specified": item.is_technical_specified,
                    "position_side": item.position_side,
                    "variant_spec": item.variant_spec,
                    "mounting_note": item.mounting_note,
                }
                for item in request.items
            ]
            try:
                await asyncio.to_thread(self.supabase.table("parts_request_items").insert(items_payload).execute)
            except Exception as exc:
                if not any(col in str(exc) for col in _MVP_ITEM_COLS):
                    raise
                base_items = [
                    {k: v for k, v in row.items() if k not in _MVP_ITEM_COLS}
                    for row in items_payload
                ]
                await asyncio.to_thread(self.supabase.table("parts_request_items").insert(base_items).execute)

    async def find_by_id(self, request_id: str) -> Optional[PartsRequest]:
        res = (
            await asyncio.to_thread(self.supabase.table("parts_requests")
            .select("*, parts_request_items(*)")
            .eq("id", request_id)
            .maybe_single().execute)
        )
        if not res or not res.data:
            return None
        return _map_request(res.data)

    async def list_open_for_quoting(self, vendor_city: Optional[str] = None) -> List[PartsRequest]:
        res = (
            await asyncio.to_thread(self.supabase.table("parts_requests")
            .select("*, parts_request_items(*)")
            .eq("status", "OPEN_FOR_QUOTING")
            .order("created_at", desc=True).execute)
        )
        if not res or not res.data:
            return []
        requests = [_map_request(r) for r in res.data]
        if not vendor_city:
            return requests
        city_norm = vendor_city.strip().lower()
        # Ola 1: solo ve solicitudes de su ciudad (o sin ciudad asignada). Ola 2: todo el corredor.
        return [
            req for req in requests
            if req.current_broadcast_wave >= 2
            or not req.origin_city
            or req.origin_city.strip().lower() == city_norm
        ]

    async def list_by_customer(self, customer_id: str) -> List[PartsRequest]:
        res = (
            await asyncio.to_thread(self.supabase.table("parts_requests")
            .select("*, parts_request_items(*)")
            .eq("customer_id", customer_id)
            .order("created_at", desc=True)
            .limit(40).execute)
        )
        if not res or not res.data:
            return []
        return [_map_request(r) for r in res.data]

    async def update_status(self, request_id: str, status: str) -> None:
        await asyncio.to_thread(self.supabase.table("parts_requests").update({
            "status": status,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }).eq("id", request_id).execute)

    async def expand_wave(self, request_id: str) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        res = (
            await asyncio.to_thread(self.supabase.table("parts_requests")
            .update({
                "current_broadcast_wave": 2,
                "wave_expanded_at": now,
                "updated_at": now,
            })
            .eq("id", request_id).execute)
        )
        if not res or not res.data:
            raise ValueError("Solicitud no encontrada.")
        try:
            await asyncio.to_thread(self.supabase.table("event_outbox").insert({
                "id": str(uuid4()),
                "topic": "request.wave_expanded",
                "payload": {"partsRequestId": request_id, "wave": 2, "expandedAt": now},
                "idempotency_key": f"wave2:{request_id}",
                "status": "pending",
                "available_at": now,
            }).execute)
        except Exception:
            pass
        return res.data[0]

    async def save_draft(self, request_id: str, draft_payload: dict) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        res = (
            await asyncio.to_thread(self.supabase.table("parts_requests")
            .update({"draft_payload": draft_payload, "updated_at": now})
            .eq("id", request_id).execute)
        )
        if not res or not res.data:
            raise ValueError("Solicitud no encontrada para guardar borrador.")
        return res.data[0]

    async def list_clarifications(self, request_id: str) -> list[dict]:
        # .execute() del cliente supabase es síncrono: correrlo en un hilo evita
        # bloquear el event loop cuando el panel dispara una llamada por pedido.
        def _query():
            return (
                self.supabase.table("request_clarifications")
                .select("*")
                .eq("parts_request_id", request_id)
                .order("created_at")
                .execute()
            )
        res = await asyncio.to_thread(_query)
        return res.data or []

    async def add_clarification(self, payload: dict) -> dict:
        res = await asyncio.to_thread(self.supabase.table("request_clarifications").insert(payload).execute)
        if not res or not res.data:
            raise Exception("No se pudo registrar la aclaración.")
        return res.data[0]

    async def answer_clarification(
        self,
        clarification_id: str,
        answer_text: Optional[str],
        answer_photo_url: Optional[str],
    ) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        res = (
            await asyncio.to_thread(self.supabase.table("request_clarifications")
            .update({
                "answer_text": answer_text,
                "answer_photo_url": answer_photo_url,
                "answered_at": now,
            })
            .eq("id", clarification_id).execute)
        )
        if not res or not res.data:
            raise ValueError("Aclaración no encontrada.")
        return res.data[0]
