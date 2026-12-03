"""Persistencia de consultas climáticas y series diarias en SQLite (Patrón Repository)."""

from __future__ import annotations

import sqlite3
from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from src.models import (
    ObservacionDiaria,
    RegistroHistorialConsulta,
    ResumenClimatico,
)


class ErrorRepositorioClimatico(RuntimeError):
    """Excepción lanzada ante fallos de acceso o escritura en la base de datos."""


class RepositorioClimatico(ABC):
    """Interfaz abstracta para la persistencia de consultas y series climáticas."""

    @abstractmethod
    def inicializar(self) -> None:
        """Prepara el almacenamiento subyacente (tablas, índices y restricciones)."""

    @abstractmethod
