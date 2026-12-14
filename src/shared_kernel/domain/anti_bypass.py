"""Motor anti-bypass de Toolbox.

Regla de negocio innegociable: toda la operación ocurre dentro del panel
interno. Está prohibido intercambiar teléfonos, enlaces, correos, redes
sociales o direcciones que permitan cerrar la operación por fuera.

El motor es determinístico (sin IA) y se aplica a:
  - texto libre de solicitudes y cotizaciones (aquí, en el dominio);
  - texto detectado por OCR en fotos públicas del marketplace.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Iterable, Optional

MAX_TEXT_LEN = 4000

# Dominios reales: evita falsos positivos con códigos de pieza tipo "1.8".
_TLDS = r"(?:com\.ar|com|ar|net|org|io|shop|store|tienda|online|site|app|link|me)"
_DOMAIN = re.compile(rf"\b[a-z0-9][a-z0-9\-]{{1,62}}\.{_TLDS}(?:/\S*)?\b", re.IGNORECASE)
_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]{2,}\b", re.IGNORECASE)
_MESSAGING = re.compile(
    r"\b(?:whats?app|wsp|wpp|watsap|guasap|telegram|instagram|facebook|tiktok)\b",
    re.IGNORECASE,
)
_HANDLE = re.compile(r"(?<![\w.])@[a-z0-9._]{3,30}\b", re.IGNORECASE)

# Marcas de dirección postal. Se exige calle/ruta/barrio explícito: "retiro en
# mostrador" es una instrucción válida y no debe bloquearse.
_ADDRESS = re.compile(
    r"\b(?:av\.?|avenida|calle|pasaje|ruta|km|barrio|b°|esquina|"
    r"al\s+lado\s+de|frente\s+al?)\s*[\.:]?\s*[\wáéíóúñ]",
    re.IGNORECASE,
)

_PHONE_CANDIDATE = re.compile(r"\+?\d[\d\s\-\.\(\)]{6,}\d")
_DATE = re.compile(r"\b\d{1,4}[-/]\d{1,2}[-/]\d{1,4}\b")
_PHONE_CONTEXT = re.compile(
    r"(?:tel[eé]?fono|tel|celular|cel|contacto|llam[aá]|whats?app|wsp)\W{0,12}$",
    re.IGNORECASE,
)

_LABELS = {
    "telefono": "un teléfono",
    "enlace": "un enlace",
    "email": "un correo electrónico",
    "whatsapp": "una vía de mensajería externa",
    "red_social": "una red social",
    "direccion": "una dirección",
}


@dataclass(frozen=True)
class BypassFinding:
    kind: str
    fragment: str

    def label(self) -> str:
        return _LABELS.get(self.kind, "un dato de contacto")


def _normalize(text: str) -> str:
    texto = unicodedata.normalize("NFKC", text or "")
    # Colapsa espacios raros que se usan para evadir el detector.
    return re.sub(r"[\u200b-\u200d\u2060\ufeff]", "", texto)


def _phone_findings(text: str, strict: bool) -> Iterable[BypassFinding]:
    fechas = [(m.start(), m.end()) for m in _DATE.finditer(text)]
    for match in _PHONE_CANDIDATE.finditer(text):
        raw = match.group(0).strip()
        digits = re.sub(r"\D", "", raw)
        if not (8 <= len(digits) <= 14):
            continue
        if any(start <= match.start() < end for start, end in fechas):
            continue

        explicito = raw.startswith("+") or digits.startswith("54") or digits.startswith("0")
        agrupado = bool(re.search(r"\d[\s\-\.]\d", raw))
        contexto = bool(_PHONE_CONTEXT.search(text[max(0, match.start() - 28):match.start()]))

        if strict:
            # En una foto (OCR) no se puede distinguir un número de pieza de un
            # teléfono con total certeza. Para reducir falsos positivos:
            # 1. Ignoramos números de 13 dígitos que empiezan con 0 (EAN-13).
            if len(digits) == 13 and digits.startswith("0"):
                continue
            # 2. Si empieza con 0, exigimos que tenga el largo de un teléfono
            # de Argentina (11 dígitos) o que tenga palabras de contexto.
            if digits.startswith("0") and len(digits) != 11 and not contexto:
                continue

            if explicito or contexto:
                yield BypassFinding("telefono", raw)
            continue

        if explicito or contexto or (agrupado and len(digits) >= 9):
            yield BypassFinding("telefono", raw)


def detect_bypass(text: Optional[str], *, strict_phone: bool = False) -> list[BypassFinding]:
    """Devuelve los datos de contacto encontrados en `text`.

    `strict_phone=True` se usa con texto leído por OCR, donde un número suelto
    puede ser un código de pieza.
    """
    if not text:
        return []
    texto = _normalize(text)
    hallazgos: list[BypassFinding] = []

    for kind, pattern in (
        ("enlace", _URL),
        ("email", _EMAIL),
        ("whatsapp", _MESSAGING),
        ("red_social", _HANDLE),
    ):
        for match in pattern.finditer(texto):
            hallazgos.append(BypassFinding(kind, match.group(0)))

    # El dominio de un correo ya quedó cubierto por la regla de email.
    emails = [(m.start(), m.end()) for m in _EMAIL.finditer(texto)]
    for match in _DOMAIN.finditer(texto):
        if any(start <= match.start() < end for start, end in emails):
            continue
        hallazgos.append(BypassFinding("enlace", match.group(0)))

    for match in _ADDRESS.finditer(texto):
        fragmento = texto[match.start(): match.start() + 60].strip()
        hallazgos.append(BypassFinding("direccion", fragmento))

    hallazgos.extend(_phone_findings(texto, strict_phone))
    return hallazgos


def assert_clean_text(text: Optional[str], field: str = "texto") -> None:
    """Lanza ValueError si el texto contiene datos para operar fuera del panel."""
    if text and len(text) > MAX_TEXT_LEN:
        raise ValueError(f"El {field} supera los {MAX_TEXT_LEN} caracteres.")

    hallazgos = detect_bypass(text)
    if not hallazgos:
        return

    motivos = sorted({h.label() for h in hallazgos})
    raise ValueError(
        f"El {field} incluye {' y '.join(motivos)}. "
        "Todo el contacto ocurre dentro del panel de Toolbox: quitá ese dato para continuar."
    )


def scan_public_image_text(ocr_text: Optional[str]) -> list[BypassFinding]:
    """Aplica el motor al texto leído por OCR en una foto pública."""
    return detect_bypass(ocr_text, strict_phone=True)
