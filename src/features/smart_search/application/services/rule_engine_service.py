"""Orquestador del motor de reglas (etapas 2 a 5)."""
from __future__ import annotations

import re

from src.features.smart_search.application.dtos.smart_search_dtos import SearchAnalysis
from src.features.smart_search.application.services.category_classification_service import CategoryClassificationService
from src.features.smart_search.application.services.synonym_service import SynonymService
from src.features.smart_search.application.services.text_normalization_service import TextNormalizationService

# Códigos OEM / alternativos: alfanuméricos con guion, con al menos una letra
# y dos dígitos (ej. 1K0 615 301, 03C115561, 6Q0413023). Evita confundir años.
_CODE_RE = re.compile(r"\b(?=[A-Z0-9-]{5,}\b)(?=[A-Z0-9-]*\d)(?=[A-Z0-9-]*[A-Z])[A-Z0-9-]+\b", re.I)


class RuleEngineService:
    def __init__(self) -> None:
        self.normalizador = TextNormalizationService()
        self.sinonimos = SynonymService()
        self.clasificador = CategoryClassificationService()

    def analizar(self, texto: str, contexto: dict | None = None) -> SearchAnalysis:
        ctx = contexto or {}
        norm = self.normalizador.normalizar(texto)
        contexto_enriquecido = {
            "positions": norm.positions,
            "engine_family": ctx.get("engine_family"),
        }
        synonym_matches = self.sinonimos.reconocer(norm.normalized, contexto_enriquecido)
        categorias = self.clasificador.clasificar(
            norm.normalized, synonym_matches, norm.is_problem_description
        )
        codigos = tuple(dict.fromkeys(m.upper() for m in _CODE_RE.findall(norm.normalized)))

        alternativas: list[str] = []
        for valor in [norm.normalized] + [s.canonical.lower() for s in synonym_matches]:
            if valor and valor not in alternativas:
                alternativas.append(valor)
        for c in categorias[:2]:
            if c.name.lower() not in alternativas:
                alternativas.append(c.name.lower())

        notas: list[str] = []
        if norm.is_problem_description:
            notas.append(
                "El texto describe un problema, no una pieza: las categorías son orientativas y no constituyen un diagnóstico."
            )
        if not categorias:
            notas.append("No se reconoció una categoría: la búsqueda se hará por texto y código.")
        if ctx.get("position") and not norm.positions:
            notas.append("Se aplicó la posición informada por el contexto del vehículo.")

        return SearchAnalysis(
            original=norm.original,
            normalized=norm.normalized,
            tokens=norm.tokens,
            synonyms=synonym_matches,
            categories=categorias,
            oem_codes=codigos,
            quantity=norm.quantity,
            positions=norm.positions or ((ctx["position"],) if ctx.get("position") else ()),
            alternative_queries=tuple(alternativas[:6]),
            is_problem_description=norm.is_problem_description,
            notes=tuple(notas),
        )
