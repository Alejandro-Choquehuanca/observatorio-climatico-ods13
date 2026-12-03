"""Persistencia de consultas climáticas y series diarias en SQLite (Patrón Repository)."""

from __future__ import annotations

import os
import sqlite3
from abc import ABC, abstractmethod
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from src.models import (
    ObservacionDiaria,
    RegistroHistorialConsulta,
    ResumenClimatico,
    UbicacionGeografica,
)


class ErrorRepositorioClimatico(RuntimeError):
    """Excepción lanzada ante fallos de acceso o escritura en la base de datos."""


class RepositorioClimatico(ABC):
    """Interfaz abstracta para la persistencia de consultas y series climáticas."""

    @abstractmethod
    def inicializar(self) -> None:
        """Prepara el almacenamiento subyacente (tablas, índices y restricciones)."""

    @abstractmethod
    def guardar_consulta(self, resumen: ResumenClimatico) -> int:
        """Persiste una consulta completa junto con su serie diaria y retorna su ID."""

    @abstractmethod
    def obtener_historial_consultas(self, limite: int = 50) -> list[RegistroHistorialConsulta]:
        """Recupera el historial reciente de consultas realizadas."""

    @abstractmethod
    def obtener_series_por_consulta(self, consulta_id: int) -> list[ObservacionDiaria]:
        """Recupera la serie diaria asociada a una consulta específica."""


class RepositorioClimaticoSQLite(RepositorioClimatico):
    """Implementación del Patrón Repository sobre SQLite para historial dinámico."""

    TABLA_CONSULTAS: str = "ConsultasClimaticas"
    TABLA_SERIES: str = "SeriesDiarias"

    def __init__(self, ruta_db: str | Path = "data/alerta_climatica.db") -> None:
        self._ruta_db = Path(ruta_db)

    @property
    def ruta_db(self) -> Path:
        """Retorna la ruta del archivo SQLite."""
        return self._ruta_db

    @contextmanager
    def _obtener_conexion(self) -> Iterator[sqlite3.Connection]:
        """Gestiona el ciclo transaccional y la activación de claves foráneas."""
        os.makedirs(self._ruta_db.parent, exist_ok=True)
        conexion = sqlite3.connect(self._ruta_db)
        conexion.row_factory = sqlite3.Row
        try:
            conexion.execute("PRAGMA foreign_keys = ON;")
            with conexion:
                yield conexion
        except sqlite3.Error as exc:
            raise ErrorRepositorioClimatico(
                f"Error de base de datos en '{self._ruta_db}': {exc}"
            ) from exc
        finally:
            conexion.close()

    def inicializar(self) -> None:
        """Asegura el directorio de datos y crea las tablas relacionales en SQLite."""
        os.makedirs(self._ruta_db.parent, exist_ok=True)
        ddl_consultas = f"""
        CREATE TABLE IF NOT EXISTS {self.TABLA_CONSULTAS} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fecha_consulta TEXT NOT NULL,
            ciudad TEXT NOT NULL,
            departamento TEXT NOT NULL,
            pais TEXT NOT NULL,
            latitud REAL NOT NULL,
            longitud REAL NOT NULL,
            altitud_m REAL,
            poblacion INTEGER,
            temp_max_promedio REAL NOT NULL,
            temp_max_pico REAL NOT NULL,
            anomalia_maxima REAL NOT NULL,
            precipitacion_10d REAL NOT NULL,
            nivel_alerta_termica TEXT NOT NULL,
            nivel_riesgo_lluvia TEXT NOT NULL,
            nivel_alerta_general TEXT NOT NULL,
            creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """
        ddl_series = f"""
        CREATE TABLE IF NOT EXISTS {self.TABLA_SERIES} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            consulta_id INTEGER NOT NULL,
            fecha TEXT NOT NULL,
            temp_max REAL NOT NULL,
            temp_min REAL NOT NULL,
            precipitacion_mm REAL NOT NULL,
            uv_max REAL NOT NULL,
            anomalia_termica REAL NOT NULL,
            es_pronostico INTEGER NOT NULL,
            nivel_alerta_termica TEXT NOT NULL,
            nivel_riesgo_lluvia TEXT NOT NULL,
            nivel_alerta_general TEXT NOT NULL,
            FOREIGN KEY (consulta_id) REFERENCES {self.TABLA_CONSULTAS}(id) ON DELETE CASCADE
        );
        """
        indice_series = f"""
        CREATE INDEX IF NOT EXISTS idx_series_consulta
        ON {self.TABLA_SERIES}(consulta_id, fecha);
        """
        with self._obtener_conexion() as conexion:
            conexion.execute(ddl_consultas)
            conexion.execute(ddl_series)
            conexion.execute(indice_series)

    def guardar_consulta(self, resumen: ResumenClimatico) -> int:
        """Almacena el encabezado de la consulta y sus 13 observaciones diarias en SQLite."""
        ubicacion = resumen.ubicacion
        sql_consulta = f"""
        INSERT INTO {self.TABLA_CONSULTAS} (
            fecha_consulta, ciudad, departamento, pais, latitud, longitud,
            altitud_m, poblacion, temp_max_promedio, temp_max_pico,
            anomalia_maxima, precipitacion_10d, nivel_alerta_termica,
            nivel_riesgo_lluvia, nivel_alerta_general
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """
        sql_serie = f"""
        INSERT INTO {self.TABLA_SERIES} (
            consulta_id, fecha, temp_max, temp_min, precipitacion_mm, uv_max,
            anomalia_termica, es_pronostico, nivel_alerta_termica,
            nivel_riesgo_lluvia, nivel_alerta_general
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """
        with self._obtener_conexion() as conexion:
            cursor = conexion.execute(
                sql_consulta,
                (
                    resumen.fecha_consulta,
                    ubicacion.nombre,
                    ubicacion.departamento,
                    ubicacion.pais,
                    ubicacion.latitud,
                    ubicacion.longitud,
                    ubicacion.altitud_m,
                    ubicacion.poblacion,
                    resumen.temp_max_promedio_serie,
                    resumen.temp_max_pico,
                    resumen.anomalia_maxima,
                    resumen.precipitacion_acumulada_10d,
                    resumen.nivel_alerta_termica,
                    resumen.nivel_riesgo_lluvia,
                    resumen.nivel_alerta_general,
                ),
            )
            consulta_id = int(cursor.lastrowid or 0)
            filas_serie = [
                (
                    consulta_id,
                    dia.fecha,
                    dia.temp_max,
                    dia.temp_min,
                    dia.precipitacion_mm,
                    dia.uv_max,
                    dia.anomalia_termica,
                    1 if dia.es_pronostico else 0,
                    dia.nivel_alerta_termica,
                    dia.nivel_riesgo_lluvia,
                    dia.nivel_alerta_general,
                )
                for dia in resumen.serie_diaria
            ]
            if filas_serie:
                conexion.executemany(sql_serie, filas_serie)
        return consulta_id

    def obtener_historial_consultas(self, limite: int = 50) -> list[RegistroHistorialConsulta]:
        """Retorna las consultas más recientes almacenadas en SQLite."""
        sql = f"""
        SELECT
            id, fecha_consulta, ciudad, departamento, pais,
            latitud, longitud, temp_max_pico, anomalia_maxima,
            precipitacion_10d, nivel_alerta_termica,
            nivel_riesgo_lluvia, nivel_alerta_general
        FROM {self.TABLA_CONSULTAS}
        ORDER BY id DESC
        LIMIT ?;
        """
        with self._obtener_conexion() as conexion:
            filas = conexion.execute(sql, (max(1, limite),)).fetchall()

        return [
            RegistroHistorialConsulta(
                id=int(fila["id"]),
                fecha_consulta=str(fila["fecha_consulta"]),
                ciudad=str(fila["ciudad"]),
                departamento=str(fila["departamento"]),
                pais=str(fila["pais"]),
                latitud=float(fila["latitud"]),
                longitud=float(fila["longitud"]),
                temp_max_pico=float(fila["temp_max_pico"]),
                anomalia_maxima=float(fila["anomalia_maxima"]),
                precipitacion_10d=float(fila["precipitacion_10d"]),
                nivel_alerta_termica=str(fila["nivel_alerta_termica"]),
                nivel_riesgo_lluvia=str(fila["nivel_riesgo_lluvia"]),
                nivel_alerta_general=str(fila["nivel_alerta_general"]),
            )
            for fila in filas
        ]

    def obtener_series_por_consulta(self, consulta_id: int) -> list[ObservacionDiaria]:
        """Recupera las observaciones diarias registradas para una consulta por su ID."""
        sql = f"""
        SELECT
            fecha, temp_max, temp_min, precipitacion_mm, uv_max,
            anomalia_termica, es_pronostico, nivel_alerta_termica,
            nivel_riesgo_lluvia, nivel_alerta_general
        FROM {self.TABLA_SERIES}
        WHERE consulta_id = ?
        ORDER BY fecha ASC;
        """
        with self._obtener_conexion() as conexion:
            filas = conexion.execute(sql, (consulta_id,)).fetchall()

        return [
            ObservacionDiaria(
                fecha=str(fila["fecha"]),
                temp_max=float(fila["temp_max"]),
                temp_min=float(fila["temp_min"]),
                precipitacion_mm=float(fila["precipitacion_mm"]),
                uv_max=float(fila["uv_max"]),
                anomalia_termica=float(fila["anomalia_termica"]),
                es_pronostico=bool(fila["es_pronostico"]),
                nivel_alerta_termica=str(fila["nivel_alerta_termica"]),
                nivel_riesgo_lluvia=str(fila["nivel_riesgo_lluvia"]),
                nivel_alerta_general=str(fila["nivel_alerta_general"]),
            )
            for fila in filas
        ]

    def obtener_ultima_consulta_por_ubicacion(
        self,
        ubicacion: "UbicacionGeografica",
    ) -> ResumenClimatico | None:
        """Recupera la última serie real guardada en SQLite para esa ciudad o coordenadas."""
        sql = f"""
        SELECT *
        FROM {self.TABLA_CONSULTAS}
        WHERE LOWER(ciudad) = LOWER(?)
           OR (ABS(latitud - ?) <= 0.15 AND ABS(longitud - ?) <= 0.15)
        ORDER BY id DESC
        LIMIT 1;
        """
        with self._obtener_conexion() as conexion:
            fila = conexion.execute(
                sql,
                (ubicacion.nombre.strip(), ubicacion.latitud, ubicacion.longitud),
            ).fetchone()

        if fila is None:
            return None

        serie = self.obtener_series_por_consulta(int(fila["id"]))
        if not serie:
            return None

        dias_hist = [d for d in serie if not d.es_pronostico] or serie
        pico_temp = max(serie, key=lambda d: d.temp_max)
        pico_lluvia = max(dias_hist, key=lambda d: d.precipitacion_mm)
        return ResumenClimatico(
            ubicacion=ubicacion,
            fecha_consulta=str(fila["fecha_consulta"]),
            serie_diaria=serie,
            temp_max_promedio_serie=float(fila["temp_max_promedio"]),
            temp_max_pico=float(fila["temp_max_pico"]),
            fecha_pico_termico=pico_temp.fecha,
            anomalia_maxima=float(fila["anomalia_maxima"]),
            anomalia_actual=dias_hist[-1].anomalia_termica,
            precipitacion_acumulada_10d=float(fila["precipitacion_10d"]),
            precipitacion_max_diaria_10d=pico_lluvia.precipitacion_mm,
            fecha_pico_lluvia=pico_lluvia.fecha,
            uv_maximo=max(d.uv_max for d in serie),
            nivel_alerta_termica=str(fila["nivel_alerta_termica"]),
            nivel_riesgo_lluvia=str(fila["nivel_riesgo_lluvia"]),
            nivel_alerta_general=str(fila["nivel_alerta_general"]),
            origen_datos="Datos en caché / Respaldo hidrometeorológico",
        )
