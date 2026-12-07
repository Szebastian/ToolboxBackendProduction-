"""WooCommerce Store API — catálogo público real, gratis y sin OAuth.

Documentación oficial:
  https://developer.woocommerce.com/docs/apis/store-api/
  https://developer.woocommerce.com/docs/apis/store-api/resources-endpoints/products/

La Store API es pública (“unauthenticated and does not require API keys or
authentication tokens”) y solo devuelve productos publicados. Consultamos el
catálogo de la tienda configurada en el momento de la búsqueda; no hacemos
scraping ni guardamos copias del catálogo ajeno.

Configuración (.env):
  WOOCOMMERCE_ENABLED=true
  WOOCOMMERCE_STORE_URL=https://mitienda.com.ar   # o mitienda.com.ar
  WOOCOMMERCE_CACHE_TTL_SECONDS=300
"""
import html
import os
import re
import time
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

from src.features.catalog.domain.ports.external_catalog_port import IExternalCatalog

_OTRAS_MARCAS = ("volkswagen", "toyota", "ford", "chevrolet", "fiat", "renault", "peugeot")
_SINONIMOS = {"parrilla": ("parrilla", "rejilla"), "rejilla": ("rejilla", "parrilla")}


def _store_url() -> str:
    raw = (os.getenv("WOOCOMMERCE_STORE_URL") or "").strip().rstrip("/")
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}"


def _limpiar_html(valor: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", " ", valor or "")).strip()


class WooCommerceStoreApiAdapter(IExternalCatalog):
    """Adaptador tolerante a fallos: ante cualquier error devuelve lista vacía."""

    def __init__(self):
        self._cache: Dict[Tuple[str, str, int], Tuple[float, List[dict]]] = {}
        self._ttl = int(os.getenv("WOOCOMMERCE_CACHE_TTL_SECONDS", "300") or 300)

    @property
    def enabled(self) -> bool:
        if (os.getenv("WOOCOMMERCE_ENABLED") or "").strip().lower() not in ("1", "true", "yes", "si"):
            return False
        return bool(_store_url())

    def _base_url(self) -> str:
        return f"{_store_url()}/wp-json/wc/store/v1"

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
            import httpx  # ya presente en el backend
            async with httpx.AsyncClient(timeout=6.0) as client:
                res = await client.get(
                    f"{base}/products",
                    params={
                        "search": q,
                        "per_page": min(max(limit, 1), 100),
                        "catalog_visibility": "search",
                    },
                    headers={
                        "Accept": "application/json",
                        "User-Agent": "ToolboxPatagonia/1.0 (catalog search)",
                    },
                )
                if res.status_code != 200:
                    return []
                data = res.json()
        except Exception:
            return []

        if not isinstance(data, list):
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
        images = [img for img in (product.get("images") or []) if isinstance(img, dict)]
        image_url = images[0].get("src") or images[0].get("thumbnail") if images else None
        if not image_url:
            return None  # el buscador muestra fotos: sin foto no publicamos la ficha

        prices = product.get("prices") or {}
        minor = prices.get("currency_minor_unit", 2)
        try:
            minor = int(minor)
        except (TypeError, ValueError):
            minor = 2
        raw = prices.get("price") or ""
        if not raw and isinstance(prices.get("price_range"), dict):
            raw = prices["price_range"].get("min_range") or ""
        try:
            price = float(raw) / (10 ** minor) if raw not in (None, "") else None
        except (TypeError, ValueError):
            price = None

        stock = product.get("low_stock_remaining")
        try:
            stock = int(stock) if stock is not None else None
        except (TypeError, ValueError):
            stock = None
        en_stock = bool(product.get("is_in_stock"))
        disponibilidad = "Disponible en la tienda" if en_stock else "Sin stock en la tienda"

        sku = product.get("sku") or product.get("global_unique_id")
        desc = _limpiar_html(
            product.get("short_description") or product.get("summary") or product.get("description") or ""
        )

        return {
            "title": product.get("name") or "",
            "image_url": image_url,
            "oem": str(sku).strip() or None if sku else None,
            "price": price,
            "currency": prices.get("currency_code") or (os.getenv("WOOCOMMERCE_CURRENCY") or "ARS").strip(),
            "permalink": product.get("permalink"),
            "stock": stock,
            "brand": None,
            "description": desc,
            "disponibilidad": disponibilidad,
            "source": "woocommerce",
        }

    @staticmethod
    def _matches(item: dict, q: str, ctx: dict) -> bool:
        """Misma política que el ML propio: todas las palabras, sinónimos de
        carrocería, y se descarta una pieza que nombre otro auto."""
        hay = " ".join(str(item.get(k) or "") for k in ("title", "oem", "description", "brand")).lower()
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
