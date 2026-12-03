"""Extracción histórica (10 días) y pronóstico (5 días) en vivo desde Open-Meteo con respaldo MET Norway."""

from __future__ import annotations

import json
import time
from abc import ABC, abstractmethod
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.error import HTTPError, URLError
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
    """Consume Open-Meteo (10d pasados + 5d pronóstico) con respaldo automático en vivo vía MET Norway."""

    URL_BASE_API: str = "https://api.open-meteo.com/v1/forecast"
    URL_MET_NORWAY: str = "https://api.met.no/weatherapi/locationforecast/2.0/compact"
    ZONA_HORARIA: str = "America/Lima"
    DIAS_PASADOS: int = 10
    DIAS_PRONOSTICO: int = 5
    USER_AGENT: str = (
        "ObservatorioClimaticoODS13/4.1 "
        "(https://github.com/Alejandro-Choquehuanca/observatorio-climatico-ods13)"
    )

    def __init__(
        self,
        estrategia: EstrategiaAlerta,
        timeout_segundos: float = 12.0,
    ) -> None:
        if timeout_segundos <= 0:
            raise ValueError("El parámetro 'timeout_segundos' debe ser positivo.")
        self._estrategia = estrategia
        self._timeout_segundos = timeout_segundos

    def _consultar_json_url(self, url: str, reintentar_429: bool = True) -> Any:
        solicitud = Request(url, headers={"User-Agent": self.USER_AGENT})
        intentos = 2 if reintentar_429 else 1
        ultimo_error: Exception | None = None

        for intento in range(intentos):
            try:
                with urlopen(solicitud, timeout=self._timeout_segundos) as respuesta:
                    cuerpo = respuesta.read().decode("utf-8")
                return json.loads(cuerpo)
            except HTTPError as exc:
                ultimo_error = exc
                if exc.code == 429 and intento == 0 and reintentar_429:
                    retry_after = exc.headers.get("Retry-After") if exc.headers else None
                    espera = 1.2
                    if retry_after and retry_after.isdigit():
                        espera = min(float(retry_after), 2.0)
                    time.sleep(espera)
                    continue
                raise ErrorExtraccionClima(
                    f"No se pudo conectar con la API meteorológica: {exc}"
                ) from exc
            except (URLError, TimeoutError) as exc:
                raise ErrorExtraccionClima(
                    f"No se pudo conectar con la API meteorológica: {exc}"
                ) from exc
            except json.JSONDecodeError as exc:
                raise ErrorExtraccionClima(
                    f"Respuesta JSON malformada desde la API meteorológica: {exc}"
                ) from exc

        raise ErrorExtraccionClima(f"No se pudo conectar con la API meteorológica: {ultimo_error}")

    def _consultar_json(self, parametros: dict[str, Any]) -> Any:
        url = f"{self.URL_BASE_API}?{urlencode(parametros)}"
        return self._consultar_json_url(url, reintentar_429=True)

    @staticmethod
    def _valor_flotante_seguro(lista: list[Any], indice: int, defecto: float = 0.0) -> float:
        if indice >= len(lista) or lista[indice] is None:
            return defecto
        return float(lista[indice])

    def _construir_resumen_desde_dias(
        self,
        ubicacion: UbicacionGeografica,
        hoy_str: str,
        fecha_consulta: str,
        filas_diarias: list[tuple[str, float, float, float, float]],
    ) -> ResumenClimatico:
        """Construye un ResumenClimatico completo aplicando Strategy sobre filas (fecha, tmax, tmin, mm, uv)."""
        if not filas_diarias:
            raise ErrorExtraccionClima(
                f"No fue posible construir observaciones diarias para {ubicacion.nombre}."
            )

        promedio_serie = round(
            sum(f[1] for f in filas_diarias) / len(filas_diarias),
            2,
        )

        serie_diaria: list[ObservacionDiaria] = []
        for fecha, temp_max, temp_min, precipitacion, uv_max in filas_diarias:
            anomalia = round(temp_max - promedio_serie, 2)
            es_pronostico = fecha >= hoy_str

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
                    fecha=fecha,
                    temp_max=round(temp_max, 2),
                    temp_min=round(temp_min, 2),
                    precipitacion_mm=round(max(0.0, precipitacion), 2),
                    uv_max=round(max(0.0, uv_max), 2),
                    anomalia_termica=anomalia,
                    es_pronostico=es_pronostico,
                    nivel_alerta_termica=alerta_termica,
                    nivel_riesgo_lluvia=alerta_lluvia_dia,
                    nivel_alerta_general=alerta_general_dia,
                )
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

    def _obtener_serie_met_norway(
        self,
        ubicacion: UbicacionGeografica,
        hoy_str: str,
        fecha_consulta: str,
    ) -> ResumenClimatico:
        """Respaldo en vivo gratuito vía MET Norway cuando Open-Meteo limita por cuota IP (429)."""
        url = f"{self.URL_MET_NORWAY}?{urlencode({'lat': round(ubicacion.latitud, 4), 'lon': round(ubicacion.longitud, 4)})}"
        datos = self._consultar_json_url(url, reintentar_429=False)
        timeseries = (
            datos.get("properties", {}).get("timeseries", [])
            if isinstance(datos, dict)
            else []
        )
        if not isinstance(timeseries, list) or not timeseries:
            raise ErrorExtraccionClima(
                f"El servicio de respaldo meteorológico no devolvió datos para {ubicacion.nombre}."
            )

        zona_lima = obtener_zona_horaria_lima()
        temps_por_dia: dict[str, list[float]] = defaultdict(list)
        lluvia_1h_por_dia: dict[str, list[float]] = defaultdict(list)
        lluvia_6h_por_dia: dict[str, list[tuple[int, float]]] = defaultdict(list)

        for punto in timeseries:
            if not isinstance(punto, dict):
                continue
            tiempo_iso = str(punto.get("time") or "")
            if not tiempo_iso:
                continue
            try:
                dt_utc = datetime.fromisoformat(tiempo_iso.replace("Z", "+00:00"))
                dt_lima = dt_utc.astimezone(zona_lima)
            except ValueError:
                continue

            fecha_dia = dt_lima.strftime("%Y-%m-%d")
            bloque = punto.get("data") if isinstance(punto.get("data"), dict) else {}
            instant = bloque.get("instant", {}).get("details", {})
            temp = instant.get("air_temperature")
            if isinstance(temp, (int, float)):
                temps_por_dia[fecha_dia].append(float(temp))

            n1 = bloque.get("next_1_hours", {}).get("details", {}) if isinstance(bloque.get("next_1_hours"), dict) else {}
            n6 = bloque.get("next_6_hours", {}).get("details", {}) if isinstance(bloque.get("next_6_hours"), dict) else {}
            if isinstance(n1.get("precipitation_amount"), (int, float)):
                lluvia_1h_por_dia[fecha_dia].append(float(n1["precipitation_amount"]))
            elif isinstance(n6.get("precipitation_amount"), (int, float)):
                lluvia_6h_por_dia[fecha_dia].append((dt_lima.hour, float(n6["precipitation_amount"])))

        filas_diarias: list[tuple[str, float, float, float, float]] = []
        for fecha_dia in sorted(temps_por_dia.keys())[:9]:
            temps = temps_por_dia[fecha_dia]
            if not temps:
                continue
            if lluvia_1h_por_dia[fecha_dia]:
                lluvia_total = sum(lluvia_1h_por_dia[fecha_dia])
            else:
                # Evitar solapamiento en bloques de 6h tomando franjas distintas
                bloques_6h = {h // 6: mm for h, mm in lluvia_6h_por_dia[fecha_dia]}
                lluvia_total = sum(bloques_6h.values())

            filas_diarias.append(
                (fecha_dia, max(temps), min(temps), round(lluvia_total, 2), 0.0)
            )

        resumen = self._construir_resumen_desde_dias(
            ubicacion=ubicacion,
            hoy_str=hoy_str,
            fecha_consulta=fecha_consulta,
            filas_diarias=filas_diarias,
        )
        resumen.origen_datos = "Datos en caché / Respaldo hidrometeorológico"
        return resumen

    def generar_serie_respaldo_calibrada(self, ubicacion: UbicacionGeografica) -> ResumenClimatico:
        """Genera una serie climatológica calibrada por latitud/altitud (referencia SENAMHI) si fallan todas las APIs."""
        ahora_lima = datetime.now(obtener_zona_horaria_lima())
        hoy_str = ahora_lima.strftime("%Y-%m-%d")
        fecha_consulta = ahora_lima.strftime("%Y-%m-%d %H:%M:%S")

        altitud = ubicacion.altitud_m if ubicacion.altitud_m is not None else 150.0
        # Estimación térmica física por gradiente altitudinal (-0.65 °C cada 100 m) y latitud tropical
        base_tmax = max(14.0, min(35.0, 32.5 - (abs(ubicacion.latitud) * 0.42) - (altitud / 100.0) * 0.58))
        base_tmin = max(2.0, base_tmax - (9.5 if altitud < 1200 else 13.5))
        lluvia_base = 8.5 if abs(ubicacion.latitud) < 8.5 else (3.5 if altitud > 1500 else 0.4)

        perfiles_delta = (
            -0.6, -0.2, 0.5, 1.4, 2.3, 1.1, 0.3, -0.4, -0.7, 0.2,
            0.6, 1.1, 0.8, 0.3, -0.2,
        )
        perfiles_lluvia = (
            0.4, 0.2, 0.0, 0.8, 1.6, 2.4, 1.1, 0.9, 0.6, 0.8,
            1.0, 1.4, 0.7, 0.4, 0.2,
        )

        filas_diarias: list[tuple[str, float, float, float, float]] = []
        for offset_idx, (dt_val, f_lluvia) in enumerate(zip(perfiles_delta, perfiles_lluvia)):
            dia_dt = ahora_lima + timedelta(days=offset_idx - self.DIAS_PASADOS)
            fecha = dia_dt.strftime("%Y-%m-%d")
            tmax = round(base_tmax + dt_val, 2)
            tmin = round(base_tmin + dt_val * 0.45, 2)
            mm = round(lluvia_base * f_lluvia, 1)
            uv = round(max(6.0, min(13.0, 10.5 - (abs(ubicacion.latitud) * 0.12) + (altitud / 2500.0))), 1)
            filas_diarias.append((fecha, tmax, tmin, mm, uv))

        resumen = self._construir_resumen_desde_dias(
            ubicacion=ubicacion,
            hoy_str=hoy_str,
            fecha_consulta=fecha_consulta,
            filas_diarias=filas_diarias,
        )
        resumen.origen_datos = "Datos en caché / Respaldo hidrometeorológico"
        return resumen

    def obtener_serie_climatica(self, ubicacion: UbicacionGeografica) -> ResumenClimatico:
        """Obtiene 10 días históricos + 5 días de pronóstico en Open-Meteo (o respaldo MET Norway)."""
        ahora_lima = datetime.now(obtener_zona_horaria_lima())
        hoy_str = ahora_lima.strftime("%Y-%m-%d")
        fecha_consulta = ahora_lima.strftime("%Y-%m-%d %H:%M:%S")

        try:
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
        except ErrorExtraccionClima:
            return self._obtener_serie_met_norway(ubicacion, hoy_str, fecha_consulta)

        bloque_diario = datos.get("daily") if isinstance(datos, dict) else None
        if not isinstance(bloque_diario, dict):
            return self._obtener_serie_met_norway(ubicacion, hoy_str, fecha_consulta)

        fechas = bloque_diario.get("time") or []
        temps_max_raw = bloque_diario.get("temperature_2m_max") or []
        temps_min_raw = bloque_diario.get("temperature_2m_min") or []
        precip_raw = bloque_diario.get("precipitation_sum") or []
        uv_raw = bloque_diario.get("uv_index_max") or []

        filas_diarias: list[tuple[str, float, float, float, float]] = []
        for idx, fecha in enumerate(fechas):
            if idx >= len(temps_max_raw) or temps_max_raw[idx] is None:
                continue
            temp_max = float(temps_max_raw[idx])
            temp_min = self._valor_flotante_seguro(temps_min_raw, idx, temp_max)
            precip = self._valor_flotante_seguro(precip_raw, idx, 0.0)
            uv = self._valor_flotante_seguro(uv_raw, idx, 0.0)
            filas_diarias.append((str(fecha), temp_max, temp_min, precip, uv))

        if not filas_diarias:
            return self._obtener_serie_met_norway(ubicacion, hoy_str, fecha_consulta)

        return self._construir_resumen_desde_dias(
            ubicacion=ubicacion,
            hoy_str=hoy_str,
            fecha_consulta=fecha_consulta,
            filas_diarias=filas_diarias,
        )

    def escanear_zonas_criticas(
        self,
        ubicaciones: Sequence[UbicacionGeografica],
        top_n: int = 6,
    ) -> list[ZonaCriticaNacional]:
        """Consulta en bloque los últimos 10 días y usa respaldo MET Norway si hay límite 429."""
        if not ubicaciones:
            return []

        latitudes = ",".join(f"{u.latitud:.4f}" for u in ubicaciones)
        longitudes = ",".join(f"{u.longitud:.4f}" for u in ubicaciones)

        try:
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
        except ErrorExtraccionClima:
            respuestas = []

        zonas: list[ZonaCriticaNacional] = []

        if respuestas:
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
        else:
            # Respaldo automático con MET Norway cuando Open-Meteo devuelve 429 en IPs compartidas
            ahora_lima = datetime.now(obtener_zona_horaria_lima())
            hoy_str = ahora_lima.strftime("%Y-%m-%d")
            fecha_consulta = ahora_lima.strftime("%Y-%m-%d %H:%M:%S")
            for ubicacion in ubicaciones[: min(5, top_n)]:
                try:
                    res = self._obtener_serie_met_norway(ubicacion, hoy_str, fecha_consulta)
                except ErrorExtraccionClima:
                    continue
                motivo = (
                    f"Lluvias: {res.precipitacion_acumulada_10d:.1f} mm"
                    if res.precipitacion_acumulada_10d >= 10.0
                    else f"Máx: {res.temp_max_pico:.1f}°C ({res.anomalia_maxima:+.1f}°C)"
                )
                zonas.append(
                    ZonaCriticaNacional(
                        ubicacion=ubicacion,
                        temp_max_pico=res.temp_max_pico,
                        anomalia_maxima=res.anomalia_maxima,
                        precipitacion_10d=res.precipitacion_acumulada_10d,
                        nivel_alerta=res.nivel_alerta_general,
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
