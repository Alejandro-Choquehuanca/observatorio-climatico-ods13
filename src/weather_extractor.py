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
    def escanear_zonas_criticas(
        self,
        ubicaciones: Sequence[UbicacionGeografica],
        top_n: int = 6,
    ) -> list[ZonaCriticaNacional]:
        """Evalúa en bloque múltiples ubicaciones y retorna las más críticas."""


class ExtractorClimaOpenMeteo(ExtractorClima):
    """Consume la API pública de Open-Meteo (10 días pasados + 5 días de pronóstico)."""

    URL_BASE_API: str = "https://api.open-meteo.com/v1/forecast"
    ZONA_HORARIA: str = "America/Lima"
    DIAS_PASADOS: int = 10
    DIAS_PRONOSTICO: int = 3
    USER_AGENT: str = "ObservatorioClimatico-ODS13/4.0 (Python urllib; educacion)"

    def __init__(
        self,
        estrategia: EstrategiaAlerta,
        timeout_segundos: float = 12.0,
    ) -> None:
        if timeout_segundos <= 0:
            raise ValueError("El parámetro 'timeout_segundos' debe ser positivo.")
        self._estrategia = estrategia
        self._timeout_segundos = timeout_segundos

    def _consultar_json(self, parametros: dict[str, Any]) -> Any:
        url = f"{self.URL_BASE_API}?{urlencode(parametros)}"
        solicitud = Request(url, headers={"User-Agent": self.USER_AGENT})
        try:
            with urlopen(solicitud, timeout=self._timeout_segundos) as respuesta:
                cuerpo = respuesta.read().decode("utf-8")
            return json.loads(cuerpo)
        except (URLError, TimeoutError) as exc:
            raise ErrorExtraccionClima(
                f"No se pudo conectar con la API de Open-Meteo: {exc}"
            ) from exc
        except json.JSONDecodeError as exc:
            raise ErrorExtraccionClima(
                f"Respuesta JSON malformada desde Open-Meteo: {exc}"
            ) from exc

    @staticmethod
    def _valor_flotante_seguro(lista: list[Any], indice: int, defecto: float = 0.0) -> float:
        if indice >= len(lista) or lista[indice] is None:
            return defecto
        return float(lista[indice])

    def obtener_serie_climatica(self, ubicacion: UbicacionGeografica) -> ResumenClimatico:
        """Obtiene 10 días históricos + 3 días de pronóstico y clasifica alertas vía Strategy."""
        ahora_lima = datetime.now(obtener_zona_horaria_lima())
        hoy_str = ahora_lima.strftime("%Y-%m-%d")
        fecha_consulta = ahora_lima.strftime("%Y-%m-%d %H:%M:%S")

        datos = self._consultar_json(
            {
                "latitude": ubicacion.latitud,
                "longitude": ubicacion.longitud,
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum,uv_index_max",
                "past_days": self.DIAS_PASADOS,
                "forecast_days": self.DIAS_PRONOSTICO,
                "timezone": self.ZONA_HORARIA,
            }
        )

        bloque_diario = datos.get("daily") if isinstance(datos, dict) else None
        if not isinstance(bloque_diario, dict):
            raise ErrorExtraccionClima(
                f"La respuesta de Open-Meteo no contiene el bloque 'daily' para {ubicacion.nombre}."
            )

        fechas = bloque_diario.get("time") or []
        temps_max_raw = bloque_diario.get("temperature_2m_max") or []
        temps_min_raw = bloque_diario.get("temperature_2m_min") or []
        precip_raw = bloque_diario.get("precipitation_sum") or []
        uv_raw = bloque_diario.get("uv_index_max") or []

        valores_temp_validos = [
            float(valor) for valor in temps_max_raw if valor is not None
        ]
        if not fechas or not valores_temp_validos:
            raise ErrorExtraccionClima(
                f"Open-Meteo no devolvió temperaturas válidas para {ubicacion.nombre}."
            )

        promedio_serie = round(sum(valores_temp_validos) / len(valores_temp_validos), 2)

        serie_diaria: list[ObservacionDiaria] = []
        for idx, fecha in enumerate(fechas):
            if idx >= len(temps_max_raw) or temps_max_raw[idx] is None:
                continue
            temp_max = round(float(temps_max_raw[idx]), 2)
            temp_min = round(self._valor_flotante_seguro(temps_min_raw, idx, temp_max), 2)
            precipitacion = round(self._valor_flotante_seguro(precip_raw, idx, 0.0), 2)
            uv_max = round(self._valor_flotante_seguro(uv_raw, idx, 0.0), 2)
            anomalia = round(temp_max - promedio_serie, 2)
            es_pronostico = str(fecha) >= hoy_str

            alerta_termica = self._estrategia.clasificar(anomalia)
            alerta_lluvia_dia = self._estrategia.clasificar_lluvia(
                precipitacion_acumulada_10d=precipitacion,
                precipitacion_max_diaria=precipitacion,
            )
            alerta_general_dia = self._estrategia.evaluar_riesgo_general(
                alerta_termica, alerta_lluvia_dia
            )

            serie_diaria.append(
                ObservacionDiaria(
                    fecha=str(fecha),
                    temp_max=temp_max,
                    temp_min=temp_min,
                    precipitacion_mm=precipitacion,
                    uv_max=uv_max,
                    anomalia_termica=anomalia,
                    es_pronostico=es_pronostico,
                    nivel_alerta_termica=alerta_termica,
                    nivel_riesgo_lluvia=alerta_lluvia_dia,
                    nivel_alerta_general=alerta_general_dia,
                )
            )

        if not serie_diaria:
            raise ErrorExtraccionClima(
                f"No fue posible construir observaciones diarias para {ubicacion.nombre}."
            )

        dias_historicos = [d for d in serie_diaria if not d.es_pronostico] or serie_diaria
        dia_pico_termico = max(serie_diaria, key=lambda d: d.temp_max)
        dia_pico_lluvia = max(dias_historicos, key=lambda d: d.precipitacion_mm)
        dia_actual = next((d for d in serie_diaria if d.fecha == hoy_str), dias_historicos[-1])

        anomalia_maxima = max(d.anomalia_termica for d in serie_diaria)
        precip_acumulada_10d = round(sum(d.precipitacion_mm for d in dias_historicos), 2)
        precip_max_diaria_10d = round(dia_pico_lluvia.precipitacion_mm, 2)
        uv_maximo = round(max(d.uv_max for d in serie_diaria), 2)

        nivel_termico = self._estrategia.clasificar(anomalia_maxima)
        nivel_lluvia = self._estrategia.clasificar_lluvia(
            precipitacion_acumulada_10d=precip_acumulada_10d,
            precipitacion_max_diaria=precip_max_diaria_10d,
        )
        nivel_general = self._estrategia.evaluar_riesgo_general(nivel_termico, nivel_lluvia)

        return ResumenClimatico(
            ubicacion=ubicacion,
            fecha_consulta=fecha_consulta,
            serie_diaria=serie_diaria,
            temp_max_promedio_serie=promedio_serie,
            temp_max_pico=dia_pico_termico.temp_max,
            fecha_pico_termico=dia_pico_termico.fecha,
            anomalia_maxima=round(anomalia_maxima, 2),
            anomalia_actual=dia_actual.anomalia_termica,
            precipitacion_acumulada_10d=precip_acumulada_10d,
            precipitacion_max_diaria_10d=precip_max_diaria_10d,
            fecha_pico_lluvia=dia_pico_lluvia.fecha,
            uv_maximo=uv_maximo,
            nivel_alerta_termica=nivel_termico,
            nivel_riesgo_lluvia=nivel_lluvia,
            nivel_alerta_general=nivel_general,
        )

    def escanear_zonas_criticas(
        self,
        ubicaciones: Sequence[UbicacionGeografica],
        top_n: int = 6,
    ) -> list[ZonaCriticaNacional]:
        """Consulta en una sola llamada batch los últimos 10 días para priorizar zonas críticas."""
        if not ubicaciones:
            return []

        latitudes = ",".join(f"{u.latitud:.4f}" for u in ubicaciones)
        longitudes = ",".join(f"{u.longitud:.4f}" for u in ubicaciones)

        datos = self._consultar_json(
            {
                "latitude": latitudes,
                "longitude": longitudes,
                "daily": "temperature_2m_max,precipitation_sum",
                "past_days": self.DIAS_PASADOS,
                "forecast_days": 1,
                "timezone": self.ZONA_HORARIA,
            }
        )

        respuestas = [datos] if isinstance(datos, dict) else (datos if isinstance(datos, list) else [])
        zonas: list[ZonaCriticaNacional] = []

        for ubicacion, item in zip(ubicaciones, respuestas):
            if not isinstance(item, dict) or not isinstance(item.get("daily"), dict):
                continue
            diario = item["daily"]
            temps = [float(t) for t in (diario.get("temperature_2m_max") or []) if t is not None]
            lluvias = [float(p) for p in (diario.get("precipitation_sum") or []) if p is not None]
            if not temps:
                continue

            promedio = sum(temps) / len(temps)
            temp_pico = round(max(temps), 2)
            anomalia_max = round(temp_pico - promedio, 2)
            precip_10d = round(sum(lluvias), 2)
            precip_max = round(max(lluvias) if lluvias else 0.0, 2)

            alerta_termica = self._estrategia.clasificar(anomalia_max)
            alerta_lluvia = self._estrategia.clasificar_lluvia(precip_10d, precip_max)
            alerta_general = self._estrategia.evaluar_riesgo_general(alerta_termica, alerta_lluvia)

            sev_lluvia = self._estrategia.severidad(alerta_lluvia)
            sev_termica = self._estrategia.severidad(alerta_termica)
            if sev_lluvia > sev_termica:
                motivo = f"Lluvias 10d: {precip_10d:.1f} mm"
            elif sev_termica > 0:
                motivo = f"Anomalía: {anomalia_max:+.1f}°C"
            else:
                motivo = f"Máx: {temp_pico:.1f}°C | Lluvia: {precip_10d:.1f} mm"

            zonas.append(
                ZonaCriticaNacional(
                    ubicacion=ubicacion,
                    temp_max_pico=temp_pico,
                    anomalia_maxima=anomalia_max,
                    precipitacion_10d=precip_10d,
                    nivel_alerta=alerta_general,
                    motivo_riesgo=motivo,
                )
            )

        zonas.sort(
            key=lambda z: (
                self._estrategia.severidad(z.nivel_alerta),
                z.precipitacion_10d,
                z.anomalia_maxima,
            ),
            reverse=True,
        )
        return zonas[:top_n]
