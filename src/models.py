"""Modelos de dominio del Sistema Dinámico de Alerta Temprana Climática (ODS 13)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field


class ErrorValidacionClimatica(ValueError):
    """Excepción lanzada cuando una entidad de dominio no cumple las reglas de validación."""


def _validar_flotante(valor: object, nombre_campo: str) -> float:
    """Valida que un campo sea numérico finito y retorna su valor float."""
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        raise ErrorValidacionClimatica(
            f"El campo '{nombre_campo}' debe ser numérico, se recibió {type(valor).__name__}."
        )
    valor_float = float(valor)
    if not math.isfinite(valor_float):
        raise ErrorValidacionClimatica(f"El campo '{nombre_campo}' debe ser un número finito.")
    return valor_float


@dataclass(frozen=True)
class UbicacionGeografica:
    """Representa una ciudad, distrito o región resuelta dinámicamente vía geocodificación."""

    nombre: str
    latitud: float
    longitud: float
    pais: str = ""
    codigo_pais: str = ""
    departamento: str = ""
    provincia: str = ""
    altitud_m: float | None = None
    poblacion: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.nombre, str) or not self.nombre.strip():
            raise ErrorValidacionClimatica("El nombre de la ubicación no puede estar vacío.")
        lat = _validar_flotante(self.latitud, "latitud")
        lon = _validar_flotante(self.longitud, "longitud")
        if not (-90.0 <= lat <= 90.0):
            raise ErrorValidacionClimatica(f"Latitud fuera de rango válido: {lat}.")
        if not (-180.0 <= lon <= 180.0):
            raise ErrorValidacionClimatica(f"Longitud fuera de rango válido: {lon}.")

    @property
    def etiqueta_completa(self) -> str:
        """Retorna una descripción legible sin duplicar nombre y departamento."""
        partes: list[str] = [self.nombre.strip()]
        if self.departamento and self.departamento.strip().lower() != self.nombre.strip().lower():
            partes.append(self.departamento.strip())
        if self.pais:
            partes.append(self.pais.strip())
        return ", ".join(partes)


@dataclass
class ObservacionDiaria:
    """Representa las variables meteorológicas y anomalías de un día en la serie."""

    fecha: str
    temp_max: float
    temp_min: float
    precipitacion_mm: float
    uv_max: float
    anomalia_termica: float
    es_pronostico: bool = False
    nivel_alerta_termica: str = ""
    nivel_riesgo_lluvia: str = ""
    nivel_alerta_general: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.fecha, str) or not self.fecha.strip():
            raise ErrorValidacionClimatica("La fecha diaria no puede estar vacía.")
        self.fecha = self.fecha.strip()
        self.temp_max = _validar_flotante(self.temp_max, "temp_max")
        self.temp_min = _validar_flotante(self.temp_min, "temp_min")
        self.precipitacion_mm = max(0.0, _validar_flotante(self.precipitacion_mm, "precipitacion_mm"))
        self.uv_max = max(0.0, _validar_flotante(self.uv_max, "uv_max"))
        self.anomalia_termica = _validar_flotante(self.anomalia_termica, "anomalia_termica")


@dataclass
class ResumenClimatico:
    """Consolidado climático de 10 días históricos y 3 días de pronóstico para una ubicación."""

    ubicacion: UbicacionGeografica
    fecha_consulta: str
    serie_diaria: list[ObservacionDiaria] = field(default_factory=list)
    temp_max_promedio_serie: float = 0.0
    temp_max_pico: float = 0.0
    fecha_pico_termico: str = ""
    anomalia_maxima: float = 0.0
    anomalia_actual: float = 0.0
    precipitacion_acumulada_10d: float = 0.0
    precipitacion_max_diaria_10d: float = 0.0
    fecha_pico_lluvia: str = ""
    uv_maximo: float = 0.0
    nivel_alerta_termica: str = ""
    nivel_riesgo_lluvia: str = ""
    nivel_alerta_general: str = ""
    origen_datos: str = "En vivo"


@dataclass(frozen=True)
class NoticiaEvidencia:
    """Titular real extraído vía XML/RSS que documenta impactos climáticos recientes."""

    titulo: str
    fecha_publicacion: str
    fuente: str
    enlace: str
    etiqueta_impacto: str = "Alerta climática"
    url_imagen: str | None = None


@dataclass(frozen=True)
class EvidenciaVisual:
    """Fotografía real de impacto climático (inundación, desborde, lluvia extrema o sequía)."""

    url_imagen: str
    titulo: str
    fuente: str
    fecha: str
    etiqueta_impacto: str
    enlace: str = ""


@dataclass(frozen=True)
class FichaZona:
    """Ficha descriptiva y visual de una ciudad o región extraída desde Wikipedia."""

    titulo: str
    descripcion: str
    extracto: str
    url_imagen: str | None = None
    url_articulo: str | None = None


@dataclass(frozen=True)
class ZonaCriticaNacional:
    """Resultado de monitoreo nacional en vivo para una zona detectada dinámicamente."""

    ubicacion: UbicacionGeografica
    temp_max_pico: float
    anomalia_maxima: float
    precipitacion_10d: float
    nivel_alerta: str
    motivo_riesgo: str


@dataclass(frozen=True)
class RegistroHistorialConsulta:
    """Registro resumido de una consulta almacenada en la base de datos SQLite."""

    id: int
    fecha_consulta: str
    ciudad: str
    departamento: str
    pais: str
    latitud: float
    longitud: float
    temp_max_pico: float
    anomalia_maxima: float
    precipitacion_10d: float
    nivel_alerta_termica: str
    nivel_riesgo_lluvia: str
    nivel_alerta_general: str
