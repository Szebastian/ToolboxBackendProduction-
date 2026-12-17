"""Port de catálogo propio (búsqueda inteligente sobre catalog_parts + oem_part_numbers)."""
import re
from supabase import Client
from typing import List
from src.features.catalog.domain.ports.catalog_search_port import ICatalogSearch
import asyncio

_WS = re.compile(r"\s+")


def _norm(text: str) -> str:
    return _WS.sub(" ", (text or "").lower()).strip()


class SupabaseCatalogSearch(ICatalogSearch):

    def __init__(self, supabase: Client):
        self.supabase = supabase

    async def search_text(self, query: str, limit: int = 20) -> List[dict]:
        q = _norm(query)
        if not q:
            return []

        tokens = [t for t in q.split(" ") if len(t) >= 2]
        term = f"%{q}%"
        results: List[dict] = []
        vistos = set()

        # 1) catalog_parts: coincidencia directa en part_name o part_number
        try:
            parts = await asyncio.to_thread(self.supabase.table("catalog_parts").select(
                "id, part_name, part_number, default_photo_url, last_quoted_price, currency, times_quoted"
            ).or_(f"part_name.ilike.{term},part_number.ilike.{term}").order("times_quoted", desc=True).limit(limit).execute)
            
            for row in (parts.data or []):
                part_id = row["id"]
                if part_id not in vistos:
                    vistos.add(part_id)
                    results.append({
                        "title": row["part_name"].title(),
                        "image_url": row.get("default_photo_url"),
                        "oem": row.get("part_number"),
                        "price": float(row["last_quoted_price"]) if row.get("last_quoted_price") is not None else None,
                        "currency": row.get("currency") or "ARS",
                        "catalog_part_id": part_id,
                        "source": "vendor_catalog",
                    })
        except Exception:
            pass

        # 1b) Si no hubo match exacto con la frase completa, buscar por tokens principales
        if len(results) < limit and len(tokens) > 1:
            try:
                for token in tokens:
                    t_term = f"%{token}%"
                    sub_parts = await asyncio.to_thread(self.supabase.table("catalog_parts").select(
                        "id, part_name, part_number, default_photo_url, last_quoted_price, currency, times_quoted"
                    ).ilike("part_name", t_term).order("times_quoted", desc=True).limit(limit - len(results)).execute)
                    
                    for row in (sub_parts.data or []):
                        part_id = row["id"]
                        if part_id not in vistos:
                            vistos.add(part_id)
                            results.append({
                                "title": row["part_name"].title(),
                                "image_url": row.get("default_photo_url"),
                                "oem": row.get("part_number"),
                                "price": float(row["last_quoted_price"]) if row.get("last_quoted_price") is not None else None,
                                "currency": row.get("currency") or "ARS",
                                "catalog_part_id": part_id,
                                "source": "vendor_catalog",
                            })
                            if len(results) >= limit:
                                break
                    if len(results) >= limit:
                        break
            except Exception:
                pass

        # 2) oem_part_numbers: coincidencia exacta o por código OEM
        try:
            oem_rows = await asyncio.to_thread(self.supabase.table("oem_part_numbers").select(
                "oem_number, brand, catalog_part_id, vehicle_context"
            ).ilike("oem_number", term).limit(limit).execute)

            for row in (oem_rows.data or []):
                clave = f"oem-{row['oem_number']}-{row.get('brand')}"
                if clave not in vistos:
                    vistos.add(clave)
                    results.append({
                        "title": f"Repuesto OEM {row['oem_number']} ({row.get('brand') or 'Genérico'})",
                        "image_url": None,
                        "oem": row["oem_number"],
                        "price": None,
                        "currency": "ARS",
                        "catalog_part_id": row.get("catalog_part_id"),
                        "source": "vendor_catalog",
                    })
        except Exception:
            pass

        return results[:limit]
