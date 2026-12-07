"""Lookup de VIN: decodificador Mercosur local + VPIC de NHTSA (gratuito, sin key).

El decodificador local conoce los WMI argentinos/mercosureños y el prefijo de
motor, pero NO devuelve modelo. VPIC (NHTSA) puede completar marca, modelo,
año y combustible cuando el VIN fue homologado en EE.UU.; para VINs
mercosureños suele no tener datos y en ese caso el modelo se pide al usuario.

Nunca lanza por red: si VPIC falla, devolvemos solo el resultado local con un
warning. Es complementario, no una fuente de compatibilidad de repuestos: un
VIN identifica el vehículo, no el catálogo de piezas.
"""
import re
from typing import Any, Dict, List

from src.features.catalog.application.dtos.spec_mapper import to_public_dict
from src.features.catalog.infrastructure.adapters.local_vin_decoder import LocalVinDecoder

_VPIC_URL = "https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVin/{vin}?format=json"


def _clean(vin: str) -> str:
    return re.sub(r'[^A-Z0-9]', '', (vin or '').upper())


def _text(rows: List[dict], variable: str):
    for row in rows:
        if row.get("Variable") == variable:
            value = row.get("Value")
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


class NhtsaVinLookup:
    """Devuelve un dict público listo para el frontend ( mismo shape que /decode )."""

    def __init__(self, decoder=None):
        self.decoder = decoder or LocalVinDecoder()

    async def lookup(self, vin: str, engine_number: str | None = None) -> Dict[str, Any]:
        clean = _clean(vin)
        if len(clean) != 17:
            raise ValueError("El VIN debe tener 17 caracteres alfanuméricos.")

        spec = self.decoder.decode_vin(clean, engine_number)
        out = to_public_dict(spec)
        out["source"] = "local"
        warnings: list[str] = []
        used_nhtsa = False

        rows: List[dict] = []
        try:
            import httpx  # ya presente en el backend (ML adapter)
            async with httpx.AsyncClient(timeout=4.0) as client:
                res = await client.get(
                    _VPIC_URL.format(vin=clean),
                    headers={"Accept": "application/json"},
                )
                if res.status_code == 200:
                    payload = res.json() or {}
                    rows = [r for r in (payload.get("Results") or []) if isinstance(r, dict)]
        except Exception:
            warnings.append("VPIC (NHTSA) no respondió: se usó la decodificación local.")

        if rows:
            error_code = _text(rows, "Error Code") or ""
            make = _text(rows, "Make")
            model = _text(rows, "Model")
            year_raw = _text(rows, "Model Year")
            fuel = _text(rows, "Fuel Type - Primary")
            cc_raw = _text(rows, "Displacement (CC)")

            # Los VIN mercosureños no están homologados en EE.UU.: el WMI local
            # manda para la marca; VPIC solo completa lo que falta.
            if out.get("brand") in (None, "", "DESCONOCIDA") and make:
                out["brand"] = make.title()
                used_nhtsa = True
            if model and not out.get("model"):
                out["model"] = model
                used_nhtsa = True
            if not out.get("year") and year_raw and year_raw.isdigit():
                out["year"] = int(year_raw)
                used_nhtsa = True

            engine = dict(out.get("engine") or {})
            if cc_raw and not engine.get("displacement_cc"):
                try:
                    engine["displacement_cc"] = int(float(cc_raw))
                    used_nhtsa = True
                except (TypeError, ValueError):
                    pass
            if fuel and (out.get("fuel") in (None, "", "unknown")):
                out["fuel"] = fuel.lower()
                used_nhtsa = True
            if engine.get("label") in ("Motor a confirmar", None) and (cc_raw or fuel):
                litros = f"{float(cc_raw) / 1000:.1f} L" if cc_raw else None
                engine["label"] = " · ".join(x for x in (litros, fuel, "a confirmar") if x)
            out["engine"] = engine

            if "7" in error_code:
                warnings.append(
                    "NHTSA no tiene este fabricante registrado para EE.UU.; la marca se tomó del WMI local."
                )

        if not out.get("model"):
            warnings.append(
                "Este VIN no revela el modelo en las fuentes disponibles: confirmalo con la cédula verde antes de buscar."
            )
        if used_nhtsa:
            out["source"] = "nhtsa" if out.get("brand") == "DESCONOCIDA" else "mixed"
        out["warnings"] = warnings
        return out
