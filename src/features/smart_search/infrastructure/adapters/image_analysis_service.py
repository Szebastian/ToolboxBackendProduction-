"""Punto de extensión para análisis de fotos (no incluido en la primer entrega).

Las fotos del comprador, de la oferta y del catálogo se mantienen separadas.
Acá no se "confirma" ninguna identificación: solo se podrían proponer términos
de búsqueda. Los embeddings quedan para una etapa posterior.
"""
from __future__ import annotations

import os


class ImageAnalysisService:
    @property
    def enabled(self) -> bool:
        return os.getenv("SMART_SEARCH_IMAGE_AI_ENABLED", "false").lower() == "true"

    async def analizar(self, contenido: bytes, mime: str) -> dict:
        if not self.enabled:
            return {"enabled": False, "status": "deshabilitado", "terms": []}
        # La interfaz queda lista; el análisis de imágenes con IA no se activa
        # en esta entrega para no agregar costo ni datos no validados.
        return {"enabled": True, "status": "no_implementado", "terms": []}
