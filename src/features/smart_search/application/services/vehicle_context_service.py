"""Etapa 1b: contexto del vehículo. Reutiliza el decodificador existente;
no crea un segundo decodificador ni duplica la lógica del VIN."""
from __future__ import annotations

from src.features.catalog.domain.ports.vehicle_decoder_port import IVehicleDecoder
from src.features.smart_search.application.services.text_normalization_service import sin_acentos


class VehicleContextService:
    def __init__(self, decoder: IVehicleDecoder):
        self.decoder = decoder

    def resolver(
        self,
        vin: str | None = None,
        engine_number: str | None = None,
        position: str | None = None,
        brand: str | None = None,
        model: str | None = None,
    ) -> dict:
        ctx: dict = {
            "vin": vin,
            "engine_number": engine_number,
            "position": sin_acentos(position).lower() if position else None,
            "brand": brand,
            "model": model,
            "engine_family": None,
        }
        if vin or engine_number:
            try:
                spec = self.decoder.decode_vin(vin or "", engine_number)
            except Exception:
                spec = None
            if spec is not None:
                ctx["brand"] = ctx["brand"] or spec.brand
                ctx["model"] = ctx["model"] or spec.model
                ctx["year"] = spec.year
                ctx["engine_family"] = getattr(spec.engine.family, "value", str(spec.engine.family))
        return ctx
