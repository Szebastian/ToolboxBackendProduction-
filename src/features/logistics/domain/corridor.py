"""Ventanas de despacho y corredor interurbano Trelew–Madryn–Comodoro.

Las dos salidas diarias son media mañana y media tarde. El corte es 60 minutos
antes de la salida: un comprobante acreditado después del corte cae en la
siguiente tanda.
"""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

# Argentina no aplica horario de verano desde 2009: UTC-3 todo el año.
# Offset fijo para no depender de tzdata (Windows no trae la base IANA).
TZ = timezone(timedelta(hours=-3), name="America/Argentina/Buenos_Aires")

ORIGIN_CITY = "Trelew"
CORRIDOR_CITIES = ("Trelew", "Rawson", "Gaiman", "Puerto Madryn", "Comodoro Rivadavia")


@dataclass(frozen=True)
class DispatchWindow:
    key: str
    label: str
    cutoff: time
    dispatch: time


WINDOWS = (
    DispatchWindow("morning", "Media mañana", time(9, 30), time(10, 30)),
    DispatchWindow("afternoon", "Media tarde", time(15, 30), time(16, 30)),
)


def now_local() -> datetime:
    return datetime.now(TZ)


def next_cutoff(city: str, now: datetime | None = None) -> dict:
    """Devuelve la próxima salida disponible para una ciudad.

    Domingos no hay despacho. El resultado siempre es futuro (cutoff > ahora).
    """
    if now is None:
        now = now_local()
    elif now.tzinfo is None:
        now = now.replace(tzinfo=TZ)
    else:
        now = now.astimezone(TZ)

    for offset in range(0, 8):
        day: date = (now + timedelta(days=offset)).date()
        if day.weekday() == 6:  # domingo
            continue
        for window in WINDOWS:
            cutoff_at = datetime.combine(day, window.cutoff, tzinfo=TZ)
            if cutoff_at <= now:
                continue
            dispatch_at = datetime.combine(day, window.dispatch, tzinfo=TZ)
            return {
                "city": city,
                "window": window.key,
                "windowLabel": window.label,
                "cutoffAt": cutoff_at.isoformat(),
                "dispatchAt": dispatch_at.isoformat(),
                "minutesRemaining": max(0, int((cutoff_at - now).total_seconds() // 60)),
            }

    raise RuntimeError("No hay ventana de despacho disponible en los próximos días.")


def is_corridor_city(city: str) -> bool:
    return city in CORRIDOR_CITIES
