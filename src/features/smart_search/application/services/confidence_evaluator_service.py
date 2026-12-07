"""Etapa 6: evaluación de confianza CUALITATIVA.

No se genera un porcentaje: no hay calibración sobre datos reales todavía.
Los estados se derivan de señales auditables (nombre, código, categoría,
contexto del vehículo y calidad de datos). La compatibilidad nunca se infiere
de una coincidencia de texto.
"""
from __future__ import annotations

import os
import re

from src.features.smart_search.application.dtos.smart_search_dtos import (
    ConfidenceReport, MatchLevel, ResultMatch, SearchAnalysis, SmartSearchResult,
)
from src.features.smart_search.application.services.text_normalization_service import sin_acentos

_MENSAJES = {
    "exacta": "Coincidencia exacta: el nombre o código del repuesto coincide con lo reconocido.",
    "probable": "Coincidencia probable: el resultado coincide con un sinónimo o categoría reconocida.",
    "ambigua": "Resultado ambiguo: solo hay señales de categoría/contexto. Confirmá la pieza antes de pedirla.",
    "sin_resultados": "Sin resultados: las reglas no encontraron coincidencias en las fuentes disponibles.",
}


def _tokens(texto: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", sin_acentos(texto).lower()))


class ConfidenceEvaluatorService:
    def evaluar(
        self,
        resultados: list[SmartSearchResult],
        analysis: SearchAnalysis | None,
    ) -> ConfidenceReport:
        if not resultados:
            return ConfidenceReport(state="sin_resultados", message=_MENSAJES["sin_resultados"])

        peri: list[ResultMatch] = []
        niveles: list[MatchLevel] = []
        for i, r in enumerate(resultados):
            nivel, razones = self._evaluar_uno(r, analysis)
            niveles.append(nivel)
            peri.append(ResultMatch(index=i, level=nivel, reasons=tuple(razones)))

        minimo_exactas = self._minimo("SMART_SEARCH_MIN_EXACT", 1)
        if sum(1 for n in niveles if n == "exacta") >= minimo_exactas:
            estado = "exacta"
        elif any(n == "probable" for n in niveles):
            estado = "probable"
        else:
            estado = "ambigua"

        return ConfidenceReport(state=estado, message=_MENSAJES[estado], per_result=tuple(peri))

    @staticmethod
    def _minimo(variable: str, por_defecto: int) -> int:
        try:
            return max(1, int(os.getenv(variable, str(por_defecto))))
        except ValueError:
            return por_defecto

    def _evaluar_uno(
        self, r: SmartSearchResult, analysis: SearchAnalysis | None
    ) -> tuple[MatchLevel, list[str]]:
        razones: list[str] = []
        titulo = _tokens(r.title)
        canonico = _tokens(" ".join(s.canonical for s in analysis.synonyms)) if analysis else set()
        originales = _tokens(analysis.original) if analysis else set()
        oems = {o.lower() for o in (analysis.oem_codes if analysis else ())}

        # 1) Código OEM: coincidencia exacta verificable en el dato de la fuente.
        if r.oem and r.oem.strip().lower() in oems:
            razones.append("codigo_oem_coincidente")
            return "exacta", razones

        # 2) Nombre: todas las palabras canónicas están en el título.
        if canonico and canonico.issubset(titulo):
            razones.append("nombre_canonical_coincidente")
            return "exacta", razones

        # 3) Sinónimo reconocido: al menos una palabra canónica en el título.
        if canonico & titulo:
            razones.append("termino_sinonimo_en_titulo")
            razones.append("categoria=" + ",".join(c.slug for c in (analysis.categories if analysis else ())))
            return "probable", razones

        # 4) Texto original del usuario directamente en el título.
        if originales & titulo:
            razones.append("termino_original_en_titulo")
            return "probable", razones

        # 5) Solo categoría/contexto. Nunca se afirma compatibilidad por texto.
        razones.append("senal_de_categoria_o_contexto")
        if analysis and analysis.categories:
            razones.append("categoria=" + ",".join(c.slug for c in analysis.categories))
        if r.compatible == "yes":
            razones.append("fuente_marca_compatible")
        return "ambigua", razones
