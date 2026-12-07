"""Cliente mínimo de OpenRouter, aislado del flujo de cédula.

Solo se usa cuando las reglas no resuelven y el flag está activo. Nunca
registra la API key. Todo error se traduce en una excepción controlada.
"""
from __future__ import annotations

import json
import os
import re

import httpx

URL = "https://openrouter.ai/api/v1/chat/completions"


class OpenRouterError(Exception):
    pass


class OpenRouterClient:
    def __init__(self, api_key: str | None = None, model: str | None = None, timeout: float = 12.0):
        self.api_key = api_key if api_key is not None else os.getenv("OPENROUTER_API_KEY", "")
        self.model = model or os.getenv(
            "SMART_SEARCH_AI_MODEL", os.getenv("OPENROUTER_FALLBACK_PAGO", "")
        )
        self.timeout = timeout

    @property
    def configurado(self) -> bool:
        return bool(self.api_key and self.model)

    async def structured(self, system: str, user: str, max_tokens: int = 400) -> tuple[dict, str | None]:
        if not self.configurado:
            raise OpenRouterError("OpenRouter no está configurado para búsqueda inteligente")
        payload = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(URL, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            raise OpenRouterError(f"Error de red al consultar OpenRouter: {type(exc).__name__}") from exc

        if response.status_code == 429:
            raise OpenRouterError("OpenRouter devolvió 429 (límite de tasa)")
        if response.status_code >= 500:
            raise OpenRouterError(f"OpenRouter no disponible ({response.status_code})")
        if response.status_code >= 400:
            raise OpenRouterError(f"OpenRouter rechazó la solicitud ({response.status_code})")

        try:
            body = response.json()
            content = body["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise OpenRouterError("Respuesta inesperada de OpenRouter") from exc

        usage = body.get("usage") if isinstance(body, dict) else None
        limpio = re.sub(r"^```(?:json)?|```$", "", content.strip(), flags=re.I).strip()
        try:
            datos = json.loads(limpio)
        except ValueError as exc:
            raise OpenRouterError("OpenRouter no devolvió JSON válido") from exc
        if not isinstance(datos, dict):
            raise OpenRouterError("OpenRouter devolvió un JSON que no es objeto")
        meta = None
        if isinstance(usage, dict):
            meta = f"tokens={usage.get('total_tokens', '?')}"
        return datos, meta
