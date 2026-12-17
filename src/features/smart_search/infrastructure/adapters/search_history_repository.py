"""Historial y análisis de búsquedas (opcional).

Las tablas `search_history` / `search_analysis` se entregan como migración.
Mientras no se apliquen, o si el flag está apagado, el registro falla en
silencio y la búsqueda sigue funcionando igual.
"""
from __future__ import annotations

import json
import os
from typing import Any
import asyncio


class SearchHistoryRepository:
    def __init__(self, supabase: Any | None = None):
        self.supabase = supabase

    @property
    def enabled(self) -> bool:
        return os.getenv("SMART_SEARCH_PERSIST_HISTORY", "false").lower() == "true"

    async def registrar(self, payload: dict) -> None:
        if not self.enabled or self.supabase is None:
            return
        try:
            await asyncio.to_thread(self.supabase.table("search_history").insert({
                "query_original": payload.get("query"),
                "query_normalizada": payload.get("normalized"),
                "user_type": payload.get("user_type", "buyer"),
                "vin": payload.get("vin"),
                "vehicle_id": payload.get("vehicle_id"),
                "result_count": payload.get("total", 0),
                "confidence_state": payload.get("state"),
            }).execute)
        except Exception:
            pass
        try:
            await asyncio.to_thread(self.supabase.table("search_analysis").insert({
                "query_normalizada": payload.get("normalized"),
                "analysis": payload.get("analysis", {}),
                "confidence": payload.get("confidence", {}),
                "ai_used": bool(payload.get("ai_used")),
            }).execute)
        except Exception:
            pass

    @staticmethod
    def serializar(analysis, confidence) -> dict:
        return json.loads(json.dumps({
            "analysis": analysis.to_dict() if analysis else {},
            "confidence": confidence.to_dict() if confidence else {},
        }, ensure_ascii=False, default=str))
