"""Tiendanube / Nuvemshop — Storefront API (catálogo libre, real y gratuito).

Documentación oficial:
  https://nuvemshop.dev/en-US/storefront-api/getting-started
  https://nuvemshop.dev/en-US/storefront-api/resources/2026-11/product-search
  https://nuvemshop.dev/en-US/storefront-api/resources/2026-11/products

Es una API pública: para leer el catálogo NO hace falta app ni OAuth
("No token is needed"). La tienda debe tener habilitado el Storefront API; si no,
responde 403 store_not_enabled. No hacemos scraping ni guardamos copias del
catálogo ajeno: solo consultamos la API en el momento de la búsqueda y cacheamos
la respuesta unos minutos en memoria.

Configuración (.env):
  TIENDANUBE_ENABLED=true
  TIENDANUBE_STORE_ID=123456          # o, en su lugar:
  TIENDANUBE_STORE_DOMAIN=mitienda.mitiendanube.com
  TIENDANUBE_STOREFRONT_TOKEN=        # opcional (modo token)
  TIENDANUBE_CURRENCY=ARS             # moneda informada por la tienda
  TIENDANUBE_CACHE_TTL_SECONDS=300
"""
import os
import time
from typing import Any, Dict, List, Optional, Tuple

from src.features.catalog.domain.ports.external_catalog_port import IExternalCatalog

_FIELDS = "id,name,handle,images,variants,brand,tags,categories,description"
_OTRAS_MARCAS = ("volkswagen", "toyota", "ford", "chevrolet", "fiat", "renault", "peugeot")
_SINONIMOS = {"parrilla": ("parrilla", "rejilla"), "rejilla": ("rejilla", "parrilla")}


def _store_id() -> str:
    return (os.getenv("TIENDANUBE_STORE_ID") or "").strip()


def _domain() -> str:
    return (os.getenv("TIENDANUBE_STORE_DOMAIN") or "").strip().lower().rstrip("/")


def _token() -> str:
    return (os.getenv("TIENDANUBE_STOREFRONT_TOKEN") or "").strip()


class TiendanubeStorefrontAdapter(IExternalCatalog):
    """Adaptador tolerante a fallos: nunca rompe la búsqueda híbrida."""

    def __init__(self):
        self._cache: Dict[Tuple[str, str, int], Tuple[float, List[dict]]] = {}
        self._ttl = int(os.getenv("TIENDANUBE_CACHE_TTL_SECONDS", "300") or 300)
        self._store_url: Optional[str] = None

    @property
    def enabled(self) -> bool:
        if (os.getenv("TIENDANUBE_ENABLED") or "").strip().lower() not in ("1", "true", "yes", "si"):
            return False
        return bool(_store_id() or _domain())

    def _base_url(self) -> str:
        """Según docs: por store_id o por dominio propio (/api/<version>)."""
        sid, dom = _store_id(), _domain()
        if sid:
            self._store_url = f"https://{dom}" if dom else None
            return f"https://storefront-api.tiendanube.com/2026-11/stores/{sid}"
        self._store_url = f"https://{dom}"
        return f"https://{dom}/api/2026-11"

    def _headers(self) -> dict:
        headers = {
            "Accept": "application/json",
            "User-Agent": "ToolboxPatagonia/1.0 (catalog search)",
        }
        token = _token()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    async def search_products(self, query: str, vehicle_context: dict,
                              limit: int = 20) -> List[dict]:
        if not self.enabled:
            return []
        q = (query or "").strip()
        if not q:
            return []
        base = self._base_url()
        key = (base, q.lower(), limit)
        hit = self._cache.get(key)
        if hit and time.time() - hit[0] < self._ttl:
            return hit[1]

        try:
            import httpx  # ya presente en el backend (ML adapter)
            async with httpx.AsyncClient(timeout=6.0) as client:
                res = await client.get(
                    f"{base}/search/products",
                    params={
                        "q": q,
                        "fields": _FIELDS,
                        "per_page": min(max(limit, 1), 50),
                    },
                    headers=self._headers(),
                )
                if res.status_code != 200:
                    return []
                data = (res.json() or {}).get("data") or []
        except Exception:
            return []

        items: List[dict] = []
        for product in data:
            if not isinstance(product, dict):
                continue
            mapped = self._map_product(product)
            if mapped and self._matches(mapped, q, vehicle_context or {}):
                items.append(mapped)
        items = items[:limit]
        self._cache[key] = (time.time(), items)
        return items

    def _map_product(self, product: dict) -> Optional[dict]:
        variants = [v for v in (product.get("variants") or [])
                    if isinstance(v, dict) and v.get("visible", True)]
        if not variants:
            return None
        # Preferimos una variante con stock; si ninguna tiene, mostramos la primera.
        variant = next((v for v in variants if (v.get("stock") or 0) > 0), variants[0])

        images = [img for img in (product.get("images") or []) if isinstance(img, dict)]
        image_url = images[0].get("src") if images else None
        image_id = variant.get("image_id")
        if image_id:
            for img in images:
                if img.get("id") == image_id and img.get("src"):
                    image_url = img["src"]
                    break

        raw_price = variant.get("promotional_price") or variant.get("price")
        try:
            price = float(raw_price) if raw_price not in (None, "") else None
        except (TypeError, ValueError):
            price = None

        stock = variant.get("stock")
        try:
            stock = int(stock) if stock is not None else None
        except (TypeError, ValueError):
            stock = None

        oem = variant.get("mpn") or variant.get("sku") or variant.get("barcode")
        handle = product.get("handle")
        permalink = (f"{self._store_url}/products/{handle}"
                     if self._store_url and handle else None)

        return {
            "title": product.get("name") or "",
            "image_url": image_url,
            "oem": str(oem).strip() or None if oem else None,
            "price": price,
            "currency": (os.getenv("TIENDANUBE_CURRENCY") or "ARS").strip(),
            "permalink": permalink,
            "stock": stock,
            "brand": product.get("brand") or None,
            "tags": product.get("tags") or "",
            "description": product.get("description") or "",
        }

    @staticmethod
    def _matches(item: dict, q: str, ctx: dict) -> bool:
        """Misma política del ML propio: todas las palabras deben aparecer, con
        sinónimos de carrocería, y se descarta una pieza que nombre otro auto."""
        hay = " ".join(str(item.get(k) or "") for k in ("title", "oem", "tags", "brand")).lower()
        tokens = [t for t in q.lower().split() if len(t) > 1]
        if not tokens:
            return True
        if not all(
            any(word in hay for word in _SINONIMOS.get(token, (token,)))
            for token in tokens
        ):
            return False
        marca = str(ctx.get("brand") or "").lower().strip()
        if marca and marca != "desconocida":
            return not any(other in hay for other in _OTRAS_MARCAS if other != marca)
        return True
