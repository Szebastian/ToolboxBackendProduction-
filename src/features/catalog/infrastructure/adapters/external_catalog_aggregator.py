"""Agrupa las fuentes externas públicas habilitadas (Tiendanube, WooCommerce).

La búsqueda híbrida sigue viendo un solo puerto IExternalCatalog: este
agregador consulta todos los adapters activos, deduplica por URL/título y
nunca propaga errores de una fuente a las demás.
"""
import asyncio
from typing import List, Optional

from src.features.catalog.domain.ports.external_catalog_port import IExternalCatalog


class ExternalCatalogAggregator(IExternalCatalog):
    def __init__(self, adapters: Optional[List[IExternalCatalog]] = None):
        self.adapters = [a for a in (adapters or []) if a is not None and getattr(a, "enabled", True)]

    async def search_products(self, query: str, vehicle_context: dict,
                              limit: int = 20) -> List[dict]:
        if not self.adapters:
            return []
        respuestas = await asyncio.gather(
            *(a.search_products(query, vehicle_context, limit) for a in self.adapters),
            return_exceptions=True,
        )
        merged: List[dict] = []
        vistos = set()
        for respuesta in respuestas:
            if isinstance(respuesta, BaseException) or not isinstance(respuesta, list):
                continue
            for item in respuesta:
                if not isinstance(item, dict):
                    continue
                clave = (str(item.get("permalink") or item.get("title") or "")).lower()
                if clave in vistos:
                    continue
                vistos.add(clave)
                merged.append(item)
        return merged[:limit]
