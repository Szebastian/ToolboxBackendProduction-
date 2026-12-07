"""Etapa 3: diccionario de sinónimos configurable y consciente de categoría."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from src.features.smart_search.application.dtos.smart_search_dtos import SynonymMatch
from src.features.smart_search.application.services.text_normalization_service import sin_acentos

_DATA = Path(__file__).resolve().parents[2] / "infrastructure" / "data" / "synonyms.json"


@lru_cache(maxsize=1)
def _sinonimos() -> tuple[dict, ...]:
    try:
        datos = json.loads(_DATA.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    return tuple(
        d for d in datos
        if d.get("enabled", True) and d.get("term") and d.get("canonical")
    )


def recargar() -> None:
    """Permite recargar el diccionario sin reiniciar el proceso (tests / admin)."""
    _sinonimos.cache_clear()


class SynonymService:
    """Reconoce equivalentes. El contexto (posición/motorización) evitará
    usar un sinónimo delantero para una búsqueda trasera, por ejemplo."""

    def reconocer(self, normalizado: str, contexto: dict | None = None) -> tuple[SynonymMatch, ...]:
        ctx = contexto or {}
        posiciones = {sin_acentos(str(p)).lower() for p in ctx.get("positions", [])}
        motor = sin_acentos(str(ctx.get("engine_family") or "")).lower()
        texto = sin_acentos(normalizado).lower()
        encontrados: list[SynonymMatch] = []
        vistos: set[tuple[str, str]] = set()

        for entrada in _sinonimos():
            termino = sin_acentos(entrada["term"]).lower()
            if not re.search(r"(?<!\w)" + re.escape(termino) + r"(?!\w)", texto):
                continue
            contexto_requerido = [sin_acentos(str(c)).lower() for c in entrada.get("context", [])]
            if contexto_requerido and not any(c in posiciones or c == motor for c in contexto_requerido):
                continue
            canonico = str(entrada["canonical"])
            clave = (termino, canonico)
            if clave in vistos:
                continue
            vistos.add(clave)
            encontrados.append(
                SynonymMatch(
                    term=termino,
                    canonical=canonico,
                    category=entrada.get("category"),
                    reason="termino_equivalente" if termino != canonico else "termino_canonical",
                )
            )

        # Equivalencias explícitas del vehículo tienen prioridad sobre el orden del archivo.
        encontrados.sort(key=lambda m: (m.reason != "termino_equivalente", m.term))
        return tuple(encontrados)

    def canonicos(self, normalizado: str, contexto: dict | None = None, maximo: int = 3) -> tuple[str, ...]:
        vistos: list[str] = []
        for m in self.reconocer(normalizado, contexto):
            valor = m.canonical.strip().lower()
            if valor and valor not in vistos:
                vistos.append(valor)
            if len(vistos) >= maximo:
                break
        return tuple(vistos)
