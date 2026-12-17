"""Adapter Mercado Libre — catálogo PROPIO del vendedor (solo lectura, tolerante a fallos, con caché).

Política: si ML responde, devolvemos las publicaciones del dueño de la cuenta
con foto, OEM, precio y stock disponible; si falla (red, 429, 4xx/5xx) NUNCA
propagamos la excepción: devolvemos lista vacía y la búsqueda continúa.

Endpoint: GET /users/{MLA_OWNER_ID}/items/search (token app-to-app) + GET /items?ids=...
La búsqueda global (/products/search, /sites/MLA/search) está vedada por
políticas de ML (403), por lo que la integración se limita al propio vendedor.

Cache: clave = sha256(query + contexto vehicular) en tabla ml_query_cache,
TTL configurable (default 3 días). Si la caché responde, no tocamos la red.
"""
import asyncio
import hashlib
import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional
from supabase import Client
from src.features.catalog.domain.ports.ml_port import IMercadoLibreClient

_ML_USER_ITEMS = "https://api.mercadolibre.com/users/{owner}/items/search"
_ML_ITEMS_BULK = "https://api.mercadolibre.com/items"
_ML_TOKEN_URL = "https://api.mercadolibre.com/oauth/token"
_ML_SITE = "MLA"
_ML_OWNER_ID = os.getenv("MLA_OWNER_ID", "35083520")
_CACHE_TTL_DAYS = int(os.getenv("MLA_CACHE_TTL_DAYS", "3"))
_TOKEN_TTL_SECONDS = 6 * 3600  # ML devuelve el token efectivo ~6h


def _enabled() -> bool:
    return os.getenv("MLA_ENABLED", "true").strip().lower() in ("1", "true", "yes", "si")


def _client():
    try:
        import httpx
    except ImportError as e:  # pragma: no cover
        raise RuntimeError("httpx no está instalado") from e
    return httpx


def _persist_refresh(token: str) -> None:
    """ML rota el refresh token: lo guardamos en .env para sobrevivir reinicios."""
    path = Path(os.getenv("MLA_ENV_FILE") or (Path(__file__).resolve().parents[4] / ".env"))
    try:
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        out, found = [], False
        for line in lines:
            if line.startswith("MLA_USER_REFRESH_TOKEN="):
                out.append(f"MLA_USER_REFRESH_TOKEN={token}\n")
                found = True
            else:
                out.append(line)
        if not found:
            out.append(f"MLA_USER_REFRESH_TOKEN={token}\n")
        path.write_text("".join(out), encoding="utf-8")
    except Exception:
        pass  # si no se puede persistir, seguimos con el valor en memoria


class MLProductsAdapter(IMercadoLibreClient):

    def __init__(self, supabase: Optional[Client] = None):
        self.supabase = supabase
        self._token: str | None = None
        self._token_expires: float = 0.0

    async def _get_token(self) -> str | None:
        """Token del dueño de las publicaciones (refresh rotante) o app-to-app, cacheado ~6h."""
        if self._token and time.time() < self._token_expires - 60:
            return self._token
        app_id = os.getenv("MLA_CLIENT_ID")
        secret = os.getenv("MLA_CLIENT_SECRET")
        if not app_id or not secret:
            return None
        refresh = os.getenv("MLA_USER_REFRESH_TOKEN")
        access = os.getenv("MLA_USER_ACCESS_TOKEN")
        if access and not refresh:
            self._token = access
            self._token_expires = time.time() + _TOKEN_TTL_SECONDS
            return self._token
        payload = {"client_id": app_id, "client_secret": secret}
        if refresh:
            payload["grant_type"] = "refresh_token"
            payload["refresh_token"] = refresh
        else:
            payload["grant_type"] = "client_credentials"
        httpx = _client()
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                res = await client.post(
                    _ML_TOKEN_URL,
                    data=payload,
                    headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
                )
                if res.status_code != 200:
                    return None
                data = res.json()
        except Exception:
            return None
        token = (data or {}).get("access_token")
        if not token:
            return None
        new_refresh = (data or {}).get("refresh_token")
        if new_refresh:
            os.environ["MLA_USER_REFRESH_TOKEN"] = new_refresh
            if new_refresh != refresh:
                _persist_refresh(new_refresh)
        expires_in = int((data or {}).get("expires_in") or 6 * 3600)
        self._token = token
        self._token_expires = time.time() + min(expires_in, _TOKEN_TTL_SECONDS)
        return self._token

    @staticmethod
    def _map_entries(entries) -> List[dict]:
        """Mapea la respuesta bulk de /items al DTO interno (ignora errores parciales)."""
        if not isinstance(entries, list):
            entries = [entries]
        items: List[dict] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            if "body" in entry:
                code, body = entry.get("code"), entry.get("body")
            else:
                code, body = 200, entry
            if code not in (None, 200) or not isinstance(body, dict) or body.get("error"):
                continue
            attrs = {a.get("id"): (a.get("value_name") or a.get("value_id") or "")
                     for a in (body.get("attributes") or [])}
            oem = attrs.get("PART_NUMBER") or attrs.get("OEM") or None
            pictures = body.get("pictures") or [{}]
            image_url = pictures[0].get("secure_url") or pictures[0].get("url") or body.get("thumbnail")
            items.append({
                "title": body.get("title", ""),
                "image_url": image_url,
                "oem": (oem or "").strip() or None,
                "price": body.get("price"),
                "currency": body.get("currency_id"),
                "permalink": body.get("permalink"),
                "stock": body.get("available_quantity"),
            })
        return items

    @staticmethod
    def _matches(item: dict, q: str) -> bool:
        """Filtro local por título/OEM (todas las palabras de la query deben aparecer).

        En el rubro carrocería ML usa "parrilla" y "rejilla" como sinónimos en el
        mismo listado, así que tratamos ambos términos como equivalentes para no
        perder publicaciones propias al completar resultados indexados de atrasos.
        """
        hay = f"{item.get('title') or ''} {item.get('oem') or ''}".lower()
        tokens = [t for t in q.lower().split() if len(t) > 1]
        synonyms = {"parrilla": ("parrilla", "rejilla"), "rejilla": ("rejilla", "parrilla")}
        return all(
            any(word in hay for word in synonyms.get(token, (token,)))
            for token in tokens
        ) if tokens else True

    async def _fetch_all_active(self, client, headers) -> List[dict]:
        """Trae TODAS las publicaciones activas propias (sin depender del índice de ML)."""
        res = await client.get(
            _ML_USER_ITEMS.format(owner=_ML_OWNER_ID),
            params={"status": "active", "limit": "50"},
            headers=headers,
        )
        if res.status_code != 200:
            return []
        ids = (res.json() or {}).get("results") or []
        if not ids:
            return []
        det = await client.get(_ML_ITEMS_BULK, params={"ids": ",".join(ids[:50])}, headers=headers)
        if det.status_code != 200:
            return []
        return self._map_entries(det.json() or [])

    async def search_products(self, query: str, vehicle_context: dict, limit: int = 5) -> List[dict]:
        if not _enabled():
            return []
        q = (query or "").strip()
        if not q:
            return []
        cache_key = self._cache_key(q, vehicle_context or {})
        cached = await asyncio.to_thread(self._read_cache, cache_key)
        if cached is not None:
            return cached
        token = await self._get_token()
        if not token:
            return []
        httpx = _client()
        headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
        items: List[dict] = []
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                res = await client.get(
                    _ML_USER_ITEMS.format(owner=_ML_OWNER_ID),
                    params={"q": q, "status": "active", "limit": str(min(limit, 10))},
                    headers=headers,
                )
                if res.status_code != 200:
                    return []
                ids = (res.json() or {}).get("results") or []
                if ids:
                    det = await client.get(
                        _ML_ITEMS_BULK,
                        params={"ids": ",".join(ids[:limit])},
                        headers=headers,
                    )
                    if det.status_code == 200:
                        items = self._map_entries(det.json() or [])

                # ML indexa las publicaciones nuevas con demora (minutos) y eso
                # hace que la misma búsqueda devuelva resultados distintos. Si
                # faltan resultados, completamos filtrando localmente sobre
                # TODAS las publicaciones activas del vendedor.
                if len(items) < limit:
                    try:
                        all_items = await self._fetch_all_active(client, headers)
                        seen = {(it.get("permalink") or "").rstrip("/") for it in items}
                        for it in all_items:
                            if len(items) >= limit:
                                break
                            key = (it.get("permalink") or "").rstrip("/")
                            if key and key in seen:
                                continue
                            if self._matches(it, q):
                                items.append(it)
                                seen.add(key)
                    except Exception:
                        pass  # el suplemento es best-effort; nunca rompe la búsqueda
        except Exception:
            return []

        await asyncio.to_thread(self._write_cache, cache_key, q, vehicle_context or {}, items)
        return items[:limit]

    async def extract_oem_numbers(self, items: List[dict]) -> List[str]:
        seen, out = set(), []
        for it in items:
            oem = (it.get("oem") or "").strip()
            if oem and oem.lower() not in seen:
                seen.add(oem.lower())
                out.append(oem)
        return out

    # ── caché ─────────────────────────────────────────────────────────
    def _cache_key(self, query: str, vehicle_context: dict) -> str:
        # v2: invalida las entradas del viejo /products/search (items ya no vigentes)
        payload = json.dumps({"v": 2, "q": query.lower(), **(vehicle_context or {})}, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _read_cache(self, key: str) -> Optional[List[dict]]:
        if self.supabase is None:
            return None
        try:
            res = self.supabase.table("ml_query_cache").select("*").eq("cache_key", key).maybe_single().execute()
            row = res.data if res and res.data else None
            if not row:
                return None
            if datetime.fromisoformat(row["expires_at"]) < datetime.now(timezone.utc):
                return None
            # incrementa hits (best-effort)
            self.supabase.table("ml_query_cache").update({"hits": (row.get("hits") or 0) + 1}) \
                .eq("id", row["id"]).execute()
            return list(row.get("response") or [])
        except Exception:
            return None

    def _write_cache(self, key: str, query: str, vehicle_context: dict, items: List[dict]) -> None:
        if self.supabase is None:
            return
        try:
            self.supabase.table("ml_query_cache").upsert({
                "cache_key": key,
                "query": query,
                "vehicle_context": vehicle_context,
                "response": items,
                "fetched_at": datetime.now(timezone.utc).isoformat(),
                "expires_at": (datetime.now(timezone.utc) + timedelta(days=_CACHE_TTL_DAYS)).isoformat(),
            }, on_conflict="cache_key").execute()
        except Exception:
            pass  # la caché nunca rompe la búsqueda
