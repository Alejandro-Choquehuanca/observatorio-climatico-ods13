"""Extracción histórica (10 días) y pronóstico (3 días) en vivo desde Open-Meteo."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

try:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]
    ZoneInfoNotFoundError = Exception  # type: ignore[misc,assignment]

from src.models import (
    ObservacionDiaria,
    ResumenClimatico,
    UbicacionGeografica,
    ZonaCriticaNacional,
)
from src.strategies import EstrategiaAlerta


class ErrorExtraccionClima(RuntimeError):
    """Excepción lanzada ante fallos al obtener o parsear series meteorológicas."""


def obtener_zona_horaria_lima() -> timezone | Any:
    """Retorna la zona horaria America/Lima con respaldo UTC-5 para Windows sin tzdata."""
    if ZoneInfo is not None:
        try:
            return ZoneInfo("America/Lima")
        except ZoneInfoNotFoundError:
            pass
    return timezone(timedelta(hours=-5))


class ExtractorClima(ABC):
    """Interfaz abstracta para extractores de series climáticas diarias."""

    @abstractmethod
    def obtener_serie_climatica(self, ubicacion: UbicacionGeografica) -> ResumenClimatico:
        """Obtiene y evalúa la serie histórica + pronóstico para una ubicación."""

    @abstractmethod
