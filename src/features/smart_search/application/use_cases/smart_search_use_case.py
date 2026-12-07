"""Caso de uso del motor de reglas.

Envuelve el buscador actual (HybridSearchUseCase) en lugar de reemplazarlo:
primero consulta con el texto original; solo si no alcanza prueba variantes
canónicas/sinónimos. Nunca scrapéa ni inventa datos.
"""
from __future__ import annotations

import os

from src.features.catalog.application.dtos.catalog_dtos import SearchQuery, SearchVehicleContext
from src.features.catalog.application.use_cases.hybrid_search_use_case import HybridSearchUseCase
from src.features.smart_search.application.dtos.smart_search_dtos import (
    SmartSearchInput, SmartSearchResponse, SmartSearchResult,
)
from src.features.smart_search.application.services.ai_model_router_service import AIModelRouterService
from src.features.smart_search.application.services.category_classification_service import (
    categorias_disponibles,
)
from src.features.smart_search.application.services.compatibility_service import CompatibilityService
from src.features.smart_search.application.services.confidence_evaluator_service import ConfidenceEvaluatorService
from src.features.smart_search.application.services.rule_engine_service import RuleEngineService
from src.features.smart_search.application.services.vehicle_context_service import VehicleContextService


def _max_variantes() -> int:
    try:
        return max(1, min(4, int(os.getenv("SMART_SEARCH_MAX_VARIANTS", "3"))))
    except ValueError:
        return 3


class SmartSearchUseCase:
    def __init__(
        self,
        hybrid: HybridSearchUseCase,
        rule_engine: RuleEngineService | None = None,
        confidence: ConfidenceEvaluatorService | None = None,
        vehicle_context: VehicleContextService | None = None,
        ai: AIModelRouterService | None = None,
        history=None,
    ):
        self.hybrid = hybrid
        self.rules = rule_engine or RuleEngineService()
        self.confidence = confidence or ConfidenceEvaluatorService()
        self.compatibility = CompatibilityService()
        self.vehicle_context = vehicle_context
        self.ai = ai or AIModelRouterService()
        self.history = history

    async def execute(self, entrada: SmartSearchInput) -> SmartSearchResponse:
        texto = (entrada.query or "").strip()
        if not texto:
            # Regla explícita: input vacío → cero resultados.
            return SmartSearchResponse(query="", total=0, vehicle=None, results=[])

        ctx = None
        if self.vehicle_context is not None:
            ctx = self.vehicle_context.resolver(
                vin=entrada.vin,
                engine_number=entrada.engine_number,
                position=entrada.position,
                brand=entrada.brand,
                model=entrada.model,
            )
        else:
            ctx = {
                "vin": entrada.vin, "engine_number": entrada.engine_number,
                "position": entrada.position, "brand": entrada.brand,
                "model": entrada.model, "engine_family": None,
            }

        analysis = self.rules.analizar(texto, ctx)
        variantes = list(analysis.alternative_queries[: _max_variantes()])
        if not variantes:
            variantes = [analysis.normalized]

        vistos: set[str] = set()
        crudos: list[tuple[str, object]] = []
        vehicle = None
        for i, variante in enumerate(variantes):
            respuesta = await self.hybrid.execute(SearchQuery(
                query=variante,
                ctx=SearchVehicleContext(
                    vin=entrada.vin, engine_number=entrada.engine_number,
                    position=entrada.position,
                ),
                limit=entrada.limit,
            ))
            if respuesta.vehicle:
                vehicle = respuesta.vehicle
            for item in respuesta.results:
                clave = (getattr(item, "permalink", None) or f"{item.title}|{item.oem}").lower()
                if clave in vistos or not item.title:
                    continue
                vistos.add(clave)
                crudos.append((variante, item))
            # Prioridad: coincidencias exactas del texto original. Ante un lote
            # suficiente no disparamos más consultas (control de costos/DB/ML).
            if i == 0 and len(respuesta.results) >= 3:
                break

        resultados = [
            SmartSearchResult(
                title=item.title,
                source=item.source,
                image_url=item.image_url,
                oem=item.oem,
                price=item.price,
                currency=item.currency,
                compatible=item.compatible,
                catalog_part_id=item.catalog_part_id,
                permalink=item.permalink,
                stock=item.stock,
                match_level="ambigua",
                query_variant=variante,
            )
            for variante, item in crudos
        ]
        resultados = self.compatibility.filtrar(resultados)
        reporte = self.confidence.evaluar(resultados, analysis)
        niveles = reporte.levels_by_index
        razones = {m.index: m.reasons for m in reporte.per_result}
        resultados = [
            SmartSearchResult(
                title=r.title, source=r.source, image_url=r.image_url, oem=r.oem,
                price=r.price, currency=r.currency, compatible=r.compatible,
                catalog_part_id=r.catalog_part_id, permalink=r.permalink, stock=r.stock,
                match_level=niveles.get(i, "ambigua"),
                match_reasons=razones.get(i, ()),
                query_variant=r.query_variant,
            )
            for i, r in enumerate(resultados)
        ]

        sugerencia = None
        if reporte.state in ("ambigua", "sin_resultados"):
            sugerencia = await self.ai.sugerir(
                analysis, [str(c["slug"]) for c in categorias_disponibles()]
            )

        if self.history is not None:
            serializado = self.history.serializar(analysis, reporte)
            await self.history.registrar({
                "query": analysis.original,
                "normalized": analysis.normalized,
                "user_type": entrada.user_type,
                "vin": entrada.vin,
                "vehicle_id": None,
                "total": len(resultados),
                "state": reporte.state,
                **serializado,
                "ai_used": bool(sugerencia and sugerencia.used),
            })

        return SmartSearchResponse(
            query=analysis.original,
            total=len(resultados),
            vehicle=vehicle,
            results=resultados,
            analysis=analysis,
            confidence=reporte,
            ai=sugerencia,
        )
