"""Etapa 7: respaldo de IA, condicional y con control de costos.

Reglas:
- Deshabilitado por defecto (SMART_SEARCH_AI_ENABLED=true para activar).
- Un solo modelo configurable, un solo intento por consulta.
- Caché en memoria por texto normalizado + categorías.
- Tope de llamadas por proceso.
- Nunca confirma diagnóstico ni compatibilidad.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass

from src.features.smart_search.application.dtos.smart_search_dtos import AISuggestion, SearchAnalysis
from src.features.smart_search.infrastructure.adapters.openrouter_client import OpenRouterClient, OpenRouterError

SYSTEM = (
    "Sos un asistente de catálogo de autopartes. Respondé SOLO con un objeto JSON válido: "
    '{"categorias": ["slug"], "terminos": ["texto"], "pregunta": "texto o null"}. '
    "No diagnostiques fallas mecánicas. No afirmes compatibilidad con ningún vehículo. "
    "Usá términos de catálogo, genéricos y verificables. Si no sabés, devolvé listas vacías."
)


@dataclass
class _CacheEntry:
    expira: float
    sugerencia: AISuggestion


class AIModelRouterService:
    def __init__(self, client: OpenRouterClient | None = None):
        self.client = client or OpenRouterClient()
        self._cache: dict[str, _CacheEntry] = {}
        self._llamadas = 0

    @property
    def enabled(self) -> bool:
        return os.getenv("SMART_SEARCH_AI_ENABLED", "false").lower() == "true"

    @property
    def _maximo(self) -> int:
        try:
            return max(0, int(os.getenv("SMART_SEARCH_AI_MAX_CALLS", "20")))
        except ValueError:
            return 20

    @property
    def _ttl(self) -> int:
        try:
            return max(60, int(os.getenv("SMART_SEARCH_AI_CACHE_TTL", "1800")))
        except ValueError:
            return 1800

    async def sugerir(self, analysis: SearchAnalysis, categorias_validas: list[str]) -> AISuggestion | None:
        if not self.enabled or not self.client.configurado:
            return None
        if self._llamadas >= self._maximo:
            return AISuggestion(False, "presupuesto_de_llamadas_agotado")
        clave = f"{analysis.normalized}|{','.join(c.slug for c in analysis.categories)}"
        entradas = self._cache.get(clave)
        if entradas and entradas.expira > time.time():
            return entradas.sugerencia

        user = json.dumps({
            "texto_original": analysis.original,
            "texto_normalizado": analysis.normalized,
            "categorias_reconocidas": [c.slug for c in analysis.categories],
            "categorias_validas": categorias_validas,
            "es_descripcion_de_problema": analysis.is_problem_description,
        }, ensure_ascii=False)

        self._llamadas += 1
        try:
            datos, meta = await self.client.structured(SYSTEM, user)
        except OpenRouterError as exc:
            print(json.dumps({"evento": "smart_search_ai_error", "detalle": str(exc)}, ensure_ascii=False))
            return AISuggestion(False, "respaldo_de_ia_no_disponible")

        sug = AISuggestion(
            used=True,
            reason="reglas_insuficientes",
            categories=tuple(str(x) for x in datos.get("categorias", []) if isinstance(x, str))[:5],
            terms=tuple(str(x) for x in datos.get("terminos", []) if isinstance(x, str))[:6],
            question=(str(datos["pregunta"]) if datos.get("pregunta") else None),
            model=self.client.model,
        )
        print(json.dumps({
            "evento": "smart_search_ai_ok",
            "modelo": self.client.model,
            "consumo": meta,
            "terminos": len(sug.terms),
        }, ensure_ascii=False))
        self._cache[clave] = _CacheEntry(time.time() + self._ttl, sug)
        return sug
