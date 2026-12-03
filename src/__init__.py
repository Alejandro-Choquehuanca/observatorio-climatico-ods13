"""Paquete principal del Observatorio Climático Nacional (ODS 13)."""

from src.analyzer import AnalizadorTendenciaClimatica, DiagnosticoClimatico, ProyeccionCincoDias
from src.evidence_extractor import (
    ErrorExtraccionEvidencia,
    ExtractorEvidencia,
    ExtractorEvidenciaWeb,
)
from src.geocoding_extractor import (
    ErrorGeocodificacion,
    ExtractorGeocodificacion,
    ExtractorGeocodificacionOpenMeteo,
)
from src.models import (
    ErrorValidacionClimatica,
    EvidenciaVisual,
    FichaZona,
    NoticiaEvidencia,
    ObservacionDiaria,
    RegistroHistorialConsulta,
    ResumenClimatico,
    UbicacionGeografica,
    ZonaCriticaNacional,
)
from src.repository import (
    ErrorRepositorioClimatico,
    RepositorioClimatico,
    RepositorioClimaticoSQLite,
)
from src.strategies import EstrategiaAlerta, EstrategiaAlertaClimatica
from src.weather_extractor import (
    ErrorExtraccionClima,
    ExtractorClima,
    ExtractorClimaOpenMeteo,
)

__all__ = [
    "AnalizadorTendenciaClimatica",
    "DiagnosticoClimatico",
    "ErrorExtraccionClima",
    "ErrorExtraccionEvidencia",
    "ErrorGeocodificacion",
    "ErrorRepositorioClimatico",
    "ErrorValidacionClimatica",
    "EstrategiaAlerta",
    "EstrategiaAlertaClimatica",
    "EvidenciaVisual",
    "ExtractorClima",
    "ExtractorClimaOpenMeteo",
    "ExtractorEvidencia",
    "ExtractorEvidenciaWeb",
    "ExtractorGeocodificacion",
    "ExtractorGeocodificacionOpenMeteo",
    "FichaZona",
    "NoticiaEvidencia",
    "ObservacionDiaria",
    "ProyeccionCincoDias",
    "RegistroHistorialConsulta",
    "RepositorioClimatico",
    "RepositorioClimaticoSQLite",
    "ResumenClimatico",
    "UbicacionGeografica",
    "ZonaCriticaNacional",
]
