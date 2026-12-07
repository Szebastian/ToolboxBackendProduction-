"""OCR local compartido (RapidOCR + onnxruntime, sin nube ni cuota).

Se usa para leer Cédulas Verdes y para escanear texto de contacto en fotos
públicas del marketplace. El modelo se instancia una sola vez por proceso.
"""
from __future__ import annotations

import io
import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)

_ocr = None
_SCAN_MAX_SIDE = 1600


def get_ocr():
    global _ocr
    if _ocr is None:
        from rapidocr_onnxruntime import RapidOCR

        _ocr = RapidOCR()
    return _ocr


def _decode(data: bytes) -> Optional[Any]:
    """Decodifica a un array RGB acotado; None si el formato no es soportado."""
    try:
        from PIL import Image
        import numpy as np

        image = Image.open(io.BytesIO(data))
        image.load()
        if image.mode != "RGB":
            image = image.convert("RGB")
        if max(image.size) > _SCAN_MAX_SIDE:
            image.thumbnail((_SCAN_MAX_SIDE, _SCAN_MAX_SIDE))
        return np.array(image)
    except Exception:
        return None


def read_text(data: bytes) -> str:
    """Devuelve el texto visible de la imagen, o cadena vacía si no hay OCR."""
    try:
        arr = _decode(data)
        resultado, _ = get_ocr()(arr if arr is not None else data)
    except Exception as exc:  # OCR es best-effort, nunca rompe la subida
        logger.warning("OCR no disponible para el análisis de imagen: %s", exc)
        return ""

    if not resultado:
        return ""
    return "\n".join(texto.strip() for _, texto, _ in resultado if texto and texto.strip())
