"""Endurecimiento de imágenes subidas al marketplace.

- Elimina metadatos (EXIF/GPS/comentarios) re-codificando la imagen.
- Escanea el texto visible con OCR local y bloquea datos de contacto.
"""
from __future__ import annotations

import io
from dataclasses import dataclass

from src.shared_kernel.domain.anti_bypass import BypassFinding, scan_public_image_text
from src.shared_kernel.infrastructure.ocr.local_ocr import read_text

_SANITIZABLE = {"image/jpeg", "image/png", "image/webp"}


@dataclass(frozen=True)
class SanitizedImage:
    data: bytes
    content_type: str
    extension: str
    metadata_stripped: bool


def sanitize_image(data: bytes, content_type: str, filename: str = "") -> SanitizedImage:
    """Re-codifica a JPEG sin metadatos cuando el formato lo permite."""
    extension = (filename.rsplit(".", 1)[-1].lower()[:5] or "jpg") if filename else "jpg"
    if content_type not in _SANITIZABLE:
        return SanitizedImage(data, content_type, extension, False)

    try:
        from PIL import Image

        image = Image.open(io.BytesIO(data))
        image.load()

        if image.mode in ("RGBA", "LA", "P"):
            image = image.convert("RGBA")
            fondo = Image.new("RGB", image.size, (255, 255, 255))
            fondo.paste(image, mask=image.split()[-1])
            image = fondo
        elif image.mode != "RGB":
            image = image.convert("RGB")

        salida = io.BytesIO()
        # `Image.save` reutiliza `info` para el segmento COM del JPEG: si no se
        # limpia, el comentario original (metadato) sobrevive a la re-codificación.
        image.info = {}
        image.save(salida, format="JPEG", quality=92, optimize=True)
        return SanitizedImage(salida.getvalue(), "image/jpeg", "jpg", True)
    except Exception:
        # Formatos no soportados por Pillow (ej. HEIC) se guardan tal cual.
        return SanitizedImage(data, content_type, extension, False)


def scan_image(data: bytes) -> list[BypassFinding]:
    """Busca teléfonos, enlaces, correos o redes visibles en la foto."""
    return scan_public_image_text(read_text(data))
