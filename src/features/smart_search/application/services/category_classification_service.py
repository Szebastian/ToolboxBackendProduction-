"""Etapa 4: clasificación en las 14 categorías del catálogo (configurable)."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from src.features.smart_search.application.dtos.smart_search_dtos import CategoryMatch, SynonymMatch
from src.features.smart_search.application.services.text_normalization_service import sin_acentos

_DATA = Path(__file__).resolve().parents[2] / "infrastructure" / "data" / "categories.json"


@lru_cache(maxsize=1)
def _categorias() -> tuple[dict, ...]:
    try:
        return tuple(json.loads(_DATA.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return ()


def categorias_disponibles() -> tuple[dict, ...]:
    return _categorias()


class CategoryClassificationService:
    def clasificar(
        self,
        normalizado: str,
        synonym_matches: tuple[SynonymMatch, ...] = (),
        es_problema: bool = False,
    ) -> tuple[CategoryMatch, ...]:
        texto = sin_acentos(normalizado).lower()
        resultados: list[CategoryMatch] = []
        vistos: set[str] = set()

        # 1) La categoría declarada por un sinónimo es la señal más fuerte.
        for s in synonym_matches:
            if s.category and s.category not in vistos:
                cat = self._por_slug(s.category)
                if cat:
                    resultados.append(CategoryMatch(cat["slug"], cat["name"], "sinonimo_reconocido"))
                    vistos.add(cat["slug"])

        for cat in _categorias():
            slug = cat["slug"]
            if slug in vistos:
                continue
            if any(sin_acentos(k).lower() in texto for k in cat.get("keywords", [])):
                resultados.append(CategoryMatch(slug, cat["name"], "termino_directo"))
                vistos.add(slug)
            elif es_problema and any(
                sin_acentos(k).lower() in texto for k in cat.get("problem_keywords", [])
            ):
                resultados.append(CategoryMatch(slug, cat["name"], "descripcion_de_problema"))
                vistos.add(slug)

        return tuple(resultados)

    @staticmethod
    def _por_slug(slug: str) -> dict | None:
        return next((c for c in _categorias() if c["slug"] == slug), None)
