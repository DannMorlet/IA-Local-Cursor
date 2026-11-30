"""Contexto de fecha y hora local para inferencias de Matick."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_DIAS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
_MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio",
          "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre")
try:
    _ZONA_CDMX = ZoneInfo("America/Mexico_City")
except ZoneInfoNotFoundError:
    # Ciudad de México mantiene UTC-06:00 todo el año desde 2023.
    _ZONA_CDMX = timezone(timedelta(hours=-6), "America/Mexico_City")


def contexto_actual(now: datetime | None = None) -> str:
    actual = (now or datetime.now(timezone.utc)).astimezone(_ZONA_CDMX)
    offset = actual.strftime("%z")
    offset = (offset[:3] + ":" + offset[3:]) if len(offset) == 5 else "desconocido"
    fecha = "%s %d de %s de %d" % (
        _DIAS[actual.weekday()], actual.day, _MESES[actual.month - 1], actual.year)
    return (
        "[RELOJ DEL SISTEMA — dato actual para este turno]\n"
        "Fecha local: %s.\n"
        "Hora de Ciudad de México: %02d:%02d:%02d (%s; UTC%s).\n"
        "Marca de tiempo ISO 8601: %s.\n"
        "Si preguntan la fecha u hora, responde con estos datos sin pedir una búsqueda web. "
        "La hora corresponde al momento de generar este turno."
        % (fecha, actual.hour, actual.minute, actual.second, "America/Mexico_City", offset,
           actual.isoformat(timespec="seconds"))
    )


def agregar_contexto(contexto: str, limite: int | None = None) -> str:
    reloj = contexto_actual()
    base = str(contexto or "").strip()
    if limite is not None:
        limite = max(0, int(limite))
        base = base[:max(0, limite - len(reloj) - 2)]
    return (base + "\n\n" if base else "") + reloj
