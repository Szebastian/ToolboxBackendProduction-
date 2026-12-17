from datetime import datetime, timezone
from typing import List
from uuid import uuid4

from supabase import Client

from src.features.vendor_quoting.domain.ports.vendor_quote_repository_port import IVendorQuoteRepository
from src.features.vendor_quoting.domain.quote import VendorQuote
import asyncio

# Proyección pública: marca, precio y ciudad. Nunca vendor_id, teléfono,
# nombre comercial ni dirección del local.
_PUBLIC_COLUMNS = (
    "id, parts_request_id, total_amount, currency, validity_hours, expires_at, "
    "status, notes, item_photo_url, part_brand, item_condition, package_size, "
    "oversized_surcharge, branch_city, created_at"
)
_PRIVATE_COLUMNS = (
    "id, parts_request_id, vendor_id, total_amount, currency, validity_hours, expires_at, "
    "status, notes, item_photo_url, part_brand, item_condition, package_size, "
    "oversized_surcharge, prep_confirmed_at, stock_issue_reported_at, created_at"
)
_FALLBACK_PUBLIC_COLUMNS = (
    "id, parts_request_id, total_amount, currency, validity_hours, expires_at, "
    "status, notes, item_photo_url, created_at"
)
_OPTIONAL_COLS = (
    "part_brand", "item_condition", "package_size",
    "oversized_surcharge", "prep_confirmed_at", "stock_issue_reported_at",
)


def _to_quote(q: dict) -> VendorQuote:
    return VendorQuote(
        id=q["id"],
        parts_request_id=q["parts_request_id"],
        vendor_id=q.get("vendor_id"),
        total_amount=float(q["total_amount"]),
        currency=q["currency"],
        validity_hours=q["validity_hours"],
        expires_at=datetime.fromisoformat(q["expires_at"]),
        status=q["status"],
        notes=q.get("notes"),
        item_photo_url=q.get("item_photo_url"),
        part_brand=q.get("part_brand"),
        item_condition=q.get("item_condition"),
        branch_city=q.get("branch_city"),
        package_size=q.get("package_size") or "standard",
        oversized_surcharge=float(q.get("oversized_surcharge") or 0),
        prep_confirmed_at=q.get("prep_confirmed_at"),
        stock_issue_reported_at=q.get("stock_issue_reported_at"),
        created_at=datetime.fromisoformat(q["created_at"]),
    )


class SupabaseVendorQuoteRepository(IVendorQuoteRepository):
    def __init__(self, supabase: Client):
        self.supabase = supabase

    async def create(self, quote: VendorQuote) -> None:
        payload = {
            "id": quote.id,
            "parts_request_id": quote.parts_request_id,
            "vendor_id": quote.vendor_id,
            "total_amount": quote.total_amount,
            "currency": quote.currency,
            "validity_hours": quote.validity_hours,
            "expires_at": quote.expires_at.isoformat(),
            "status": quote.status,
            "notes": quote.notes,
            "item_photo_url": quote.item_photo_url,
            "part_brand": quote.part_brand,
            "item_condition": quote.item_condition,
            "package_size": quote.package_size,
            "oversized_surcharge": quote.oversized_surcharge,
        }
        res = await asyncio.to_thread(self._insert_quote, payload)
        if not res.data and hasattr(res, "error") and res.error:
            raise Exception(f"Error Supabase Vendor Quotes: {res.error}")

    def _insert_quote(self, payload: dict):
        try:
            return self.supabase.table("vendor_quotes").insert(payload).execute()
        except Exception as exc:
            mensaje = str(exc)
            if not any(col in mensaje for col in _OPTIONAL_COLS):
                raise
            clean_payload = {k: v for k, v in payload.items() if k not in _OPTIONAL_COLS}
            return self.supabase.table("vendor_quotes").insert(clean_payload).execute()

    async def find_by_request_id(self, request_id: str) -> List[VendorQuote]:
        """Listado que ve el comprador: solo la vista pública y anónima."""
        try:
            res = (
                await asyncio.to_thread(self.supabase.table("buyer_visible_quotes")
                .select(_PUBLIC_COLUMNS)
                .eq("parts_request_id", request_id)
                .order("created_at", desc=True).execute)
            )
        except Exception:
            res = (
                await asyncio.to_thread(self.supabase.table("vendor_quotes")
                .select(_FALLBACK_PUBLIC_COLUMNS + ", vendor_id")
                .eq("parts_request_id", request_id)
                .order("created_at", desc=True).execute)
            )
            if not res or not res.data:
                return []
            # Sin la vista pública, la ciudad se resuelve desde los locales
            # aprobados. `vendor_id` se usa sólo acá y se descarta enseguida:
            # nunca llega a la respuesta del comprador.
            rows = res.data
            city_by_vendor = await asyncio.to_thread(self._cities_by_vendor, {r.get("vendor_id") for r in rows if r.get("vendor_id")})
            for row in rows:
                row["branch_city"] = city_by_vendor.get(row.get("vendor_id"))
                row.pop("vendor_id", None)
            return [_to_quote(q) for q in rows]
        if not res or not res.data:
            return []
        return [_to_quote(q) for q in res.data]

    async def find_by_customer(self, customer_id: str) -> List[VendorQuote]:
        """Todas las cotizaciones de las solicitudes de un comprador, en una
        sola consulta. La usa el panel del comprador para refrescarse sin
        hacer una llamada por cada pedido."""
        req = (
            await asyncio.to_thread(self.supabase.table("parts_requests")
            .select("id")
            .eq("customer_id", customer_id).execute)
        )
        request_ids = [r["id"] for r in (req.data or [])]
        if not request_ids:
            return []
        try:
            res = (
                await asyncio.to_thread(self.supabase.table("buyer_visible_quotes")
                .select(_PUBLIC_COLUMNS)
                .in_("parts_request_id", request_ids)
                .order("created_at", desc=True).execute)
            )
        except Exception:
            res = (
                await asyncio.to_thread(self.supabase.table("vendor_quotes")
                .select(_FALLBACK_PUBLIC_COLUMNS + ", vendor_id")
                .in_("parts_request_id", request_ids)
                .order("created_at", desc=True).execute)
            )
            if not res or not res.data:
                return []
            rows = res.data
            city_by_vendor = await asyncio.to_thread(self._cities_by_vendor, {r.get("vendor_id") for r in rows if r.get("vendor_id")})
            for row in rows:
                row["branch_city"] = city_by_vendor.get(row.get("vendor_id"))
                row.pop("vendor_id", None)
            return [_to_quote(q) for q in rows]
        if not res or not res.data:
            return []
        return [_to_quote(q) for q in res.data]

    def _cities_by_vendor(self, vendor_ids: set) -> dict:
        """Mapa vendor_id → ciudad del local, sin exponer la identidad."""
        if not vendor_ids:
            return {}
        try:
            res = (
                self.supabase.table("stores")
                .select("owner_id, city")
                .in_("owner_id", list(vendor_ids))
                .execute()
            )
        except Exception:
            return {}
        return {
            row["owner_id"]: row.get("city")
            for row in (res.data or [])
            if row.get("owner_id")
        }

    async def find_by_vendor_id(self, vendor_id: str) -> List[VendorQuote]:
        try:
            res = (
                await asyncio.to_thread(self.supabase.table("vendor_quotes")
                .select(_PRIVATE_COLUMNS)
                .eq("vendor_id", vendor_id)
                .order("created_at", desc=True).execute)
            )
        except Exception:
            res = (
                await asyncio.to_thread(self.supabase.table("vendor_quotes")
                .select(_FALLBACK_PUBLIC_COLUMNS + ", vendor_id")
                .eq("vendor_id", vendor_id)
                .order("created_at", desc=True).execute)
            )
        if not res or not res.data:
            return []
        return [_to_quote(q) for q in res.data]

    async def update_quote(self, quote_id: str, updates: dict) -> dict:
        res = (
            await asyncio.to_thread(self.supabase.table("vendor_quotes")
            .update(updates)
            .eq("id", quote_id)
            .eq("status", "SUBMITTED").execute)
        )
        if not res or not res.data:
            raise ValueError("Cotización no encontrada o ya fue aceptada/cerrada.")
        return res.data[0]

    async def confirm_preparation(self, quote_id: str) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        res = (
            await asyncio.to_thread(self.supabase.table("vendor_quotes")
            .update({"prep_confirmed_at": now})
            .eq("id", quote_id).execute)
        )
        if not res or not res.data:
            raise ValueError("Cotización no encontrada.")
        try:
            await asyncio.to_thread(self.supabase.table("event_outbox").insert({
                "id": str(uuid4()),
                "topic": "quote.prep_confirmed",
                "payload": {"quoteId": quote_id, "confirmedAt": now},
                "idempotency_key": f"prep:{quote_id}",
                "status": "pending",
                "available_at": now,
            }).execute)
        except Exception:
            pass
        return res.data[0]

    async def report_stock_issue(self, quote_id: str, notes: str) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        res = (
            await asyncio.to_thread(self.supabase.table("vendor_quotes")
            .update({"stock_issue_reported_at": now, "notes": notes})
            .eq("id", quote_id).execute)
        )
        if not res or not res.data:
            raise ValueError("Cotización no encontrada.")
        try:
            await asyncio.to_thread(self.supabase.table("event_outbox").insert({
                "id": str(uuid4()),
                "topic": "quote.stock_break",
                "payload": {"quoteId": quote_id, "reportedAt": now, "notes": notes},
                "idempotency_key": f"stockbreak:{quote_id}",
                "status": "pending",
                "available_at": now,
            }).execute)
        except Exception:
            pass
        return res.data[0]
