"""Asignación de una orden pagada a la próxima tanda con cupo."""
from datetime import datetime, timedelta
from typing import Optional

from src.features.logistics.domain.corridor import next_cutoff


async def assign_next_batch(repo, city: str, capacity: int = 20,
                            now: Optional[datetime] = None) -> dict:
    """Busca la próxima salida con cupo para la ciudad.

    Si la tanda inmediata está llena, avanza a la siguiente ventana.
    """
    cursor = now
    for _ in range(8):
        cutoff = next_cutoff(city, cursor)
        dispatch_date = cutoff["cutoffAt"][:10]
        batch = await repo.ensure_batch(
            city=city,
            dispatch_date=dispatch_date,
            window=cutoff["window"],
            cutoff_at=cutoff["cutoffAt"],
            capacity=capacity,
        )
        used = await repo.orders_in_batch(batch["id"])
        if used < int(batch.get("capacity") or capacity):
            return {**batch, "cutoff": cutoff, "used": used}
        cursor = datetime.fromisoformat(cutoff["cutoffAt"]) + timedelta(minutes=1)

    raise RuntimeError("No hay cupo en las próximas salidas de despacho.")
