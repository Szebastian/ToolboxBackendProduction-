"""Compatibilidad: solo respeta lo que la fuente informa explícitamente.

Una coincidencia de texto NUNCA se transforma en compatibilidad comprobada.
`unknown` se conserva (el comprador lo confirma en el resumen).
"""
from __future__ import annotations

from src.features.smart_search.application.dtos.smart_search_dtos import SmartSearchResult


class CompatibilityService:
    def filtrar(self, resultados: list[SmartSearchResult]) -> list[SmartSearchResult]:
        return [r for r in resultados if r.compatible != "no"]

    @staticmethod
    def nota(r: SmartSearchResult) -> str:
        if r.compatible == "yes":
            return "compatibilidad informada por la fuente"
        if r.compatible == "no":
            return "la fuente indica que NO es compatible"
        return "compatibilidad no verificada: confirmar antes de comprar"
