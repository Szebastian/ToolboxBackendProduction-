"""Etapa 2: normalización controlada sin destruir el texto original."""
from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from src.features.smart_search.application.dtos.smart_search_dtos import NormalizedText

_DATA = Path(__file__).resolve().parents[2] / "infrastructure" / "data" / "normalization.json"


@lru_cache(maxsize=1)
def _config() -> dict:
    try:
        return json.loads(_DATA.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"abbreviations": {}, "typos": {}, "problem_markers": [], "positions": [], "unit_words": []}


def sin_acentos(texto: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", texto or "") if not unicodedata.combining(c)
    )


def _reemplazar(texto: str, reemplazos: dict[str, str]) -> str:
    """Reemplaza términos completos (palabra o frase), nunca subcadenas sueltas."""
    for clave in sorted(reemplazos, key=len, reverse=True):
        if not clave:
            continue
        patron = r"(?<!\w)" + re.escape(clave) + r"(?!\w)"
        texto = re.sub(patron, reemplazos[clave], texto, flags=re.IGNORECASE)
    return texto


class TextNormalizationService:
    """Normaliza, extrae cantidad/posición y detecta descripción libre de problema."""

    def normalizar(self, texto: str) -> NormalizedText:
        original = (texto or "").strip()
        cfg = _config()
        base = sin_acentos(original).lower()
        base = re.sub(r"\s+", " ", base).strip()
        base = _reemplazar(base, cfg.get("abbreviations", {}))
        base = _reemplazar(base, cfg.get("typos", {}))
        base = re.sub(r"\s+", " ", base).strip()

        tokens = tuple(t for t in re.findall(r"[a-z0-9]+", base) if t)

        cantidad = None
        m = re.search(r"\b(\d{1,3})\b", base)
        if m:
            numero = int(m.group(1))
            # Un año (19xx/20xx) no es cantidad de piezas.
            if numero <= 20 or numero > 2100:
                cantidad = numero

        posiciones = tuple(
            dict.fromkeys(
                p for p in cfg.get("positions", []) if re.search(r"(?<!\w)" + re.escape(p) + r"(?!\w)", base)
            )
        )
        marcadores = cfg.get("problem_markers", [])
        es_problema = any(mark in base for mark in marcadores)

        return NormalizedText(
            original=original,
            normalized=base,
            tokens=tokens,
            quantity=cantidad,
            positions=posiciones,
            is_problem_description=es_problema,
        )
