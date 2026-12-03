"""Servidor web REST en FastAPI para el Observatorio Climático Nacional (ODS 13)."""

from __future__ import annotations

import time
from dataclasses import asdict
from io import BytesIO
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from src.analyzer import AnalizadorTendenciaClimatica
from src.evidence_extractor import ErrorExtraccionEvidencia, ExtractorEvidenciaWeb
from src.geocoding_extractor import ErrorGeocodificacion, ExtractorGeocodificacionOpenMeteo
from src.models import UbicacionGeografica
from src.repository import ErrorRepositorioClimatico, RepositorioClimaticoSQLite
from src.strategies import EstrategiaAlertaClimatica
from src.weather_extractor import ErrorExtraccionClima, ExtractorClimaOpenMeteo

BASE_DIR = Path(__file__).resolve().parent
RUTA_DB = BASE_DIR / "data" / "alerta_climatica.db"
RUTA_TEMPLATE = BASE_DIR / "templates" / "index.html"
RUTA_ASSETS = BASE_DIR / "assets"
RUTA_LOGO_SVG = RUTA_ASSETS / "logo.svg"


class CacheMemoriaTTL:
    """Caché ligera en memoria con expiración por TTL para reducir latencia en consultas repetidas."""

    def __init__(self) -> None:
        self._almacen: dict[str, tuple[float, Any]] = {}

    def obtener(self, clave: str, ttl_segundos: float) -> Any | None:
        entrada = self._almacen.get(clave)
        if entrada is None:
            return None
        timestamp, valor = entrada
        if (time.monotonic() - timestamp) > ttl_segundos:
            self._almacen.pop(clave, None)
            return None
        return valor

    def guardar(self, clave: str, valor: Any) -> None:
        self._almacen[clave] = (time.monotonic(), valor)

    def limpiar_prefijo(self, prefijo: str) -> None:
        claves = [k for k in self._almacen if k.startswith(prefijo)]
        for k in claves:
            self._almacen.pop(k, None)


# Inyección de dependencias de la capa de dominio e infraestructura (src/)
estrategia = EstrategiaAlertaClimatica()
geocodificador = ExtractorGeocodificacionOpenMeteo()
extractor_clima = ExtractorClimaOpenMeteo(estrategia=estrategia)
extractor_evidencia = ExtractorEvidenciaWeb()
analizador = AnalizadorTendenciaClimatica()
repositorio = RepositorioClimaticoSQLite(ruta_db=RUTA_DB)
repositorio.inicializar()
cache = CacheMemoriaTTL()

app = FastAPI(
    title="Observatorio Climático Nacional · ODS 13",
    description="API REST de monitoreo hidrometeorológico, proyección a 5 días y evidencia climática real.",
    version="4.0.0",
)

if RUTA_ASSETS.exists():
    app.mount("/assets", StaticFiles(directory=str(RUTA_ASSETS)), name="assets")


def _leer_logo_svg() -> str:
    if RUTA_LOGO_SVG.exists():
        return RUTA_LOGO_SVG.read_text(encoding="utf-8").strip()
    return (
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 44 44' width='36' height='36' fill='none'>"
        "<rect x='1.5' y='1.5' width='41' height='41' rx='6' fill='#16293d' stroke='#2d6a4f' stroke-width='1.5'/>"
        "<circle cx='22' cy='22' r='7' stroke='#52b788' stroke-width='2'/></svg>"
    )


def _serializar_ubicacion(ubicacion: UbicacionGeografica) -> dict[str, Any]:
    datos = asdict(ubicacion)
    datos["etiqueta_completa"] = ubicacion.etiqueta_completa
    return datos


@app.get("/", response_class=HTMLResponse)
def servir_inicio() -> HTMLResponse:
    """Sirve la interfaz web principal HTML5 + Tailwind CSS + Chart.js + Leaflet.js."""
    if not RUTA_TEMPLATE.exists():
        raise HTTPException(status_code=500, detail="No se encontró templates/index.html.")
    html = RUTA_TEMPLATE.read_text(encoding="utf-8")
    html = html.replace("{{LOGO_SVG}}", _leer_logo_svg())
    return HTMLResponse(content=html, status_code=200)


@app.get("/api/ubigeo")
def api_ubigeo() -> dict[str, Any]:
    """Retorna dinámicamente la jerarquía oficial Departamento -> Provincia -> Distritos del Perú."""
    cached = cache.obtener("ubigeo_pe", ttl_segundos=3600)
    if cached is not None:
        return {"departamentos": cached}

    try:
        catalogo = geocodificador.obtener_catalogo_ubigeo_peru()
    except ErrorGeocodificacion as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    cache.guardar("ubigeo_pe", catalogo)
    return {"departamentos": catalogo}


@app.get("/api/zonas-criticas")
def api_zonas_criticas(refresh: bool = Query(default=False)) -> dict[str, Any]:
    """Ejecuta el escaneo nacional en vivo y retorna las zonas críticas priorizadas."""
    if refresh:
        cache.limpiar_prefijo("zonas_criticas")

    cached = cache.obtener("zonas_criticas", ttl_segundos=600)
    if cached is not None:
        return {"zonas": cached}

    try:
        ubicaciones = geocodificador.descubrir_zonas_nacionales(limite=10)
        zonas = extractor_clima.escanear_zonas_criticas(ubicaciones, top_n=6)
    except (ErrorGeocodificacion, ErrorExtraccionClima) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    serializadas = [
        {
            "ubicacion": _serializar_ubicacion(z.ubicacion),
            "temp_max_pico": z.temp_max_pico,
            "anomalia_maxima": z.anomalia_maxima,
            "precipitacion_10d": z.precipitacion_10d,
            "nivel_alerta": z.nivel_alerta,
            "motivo_riesgo": z.motivo_riesgo,
        }
        for z in zonas
    ]
    cache.guardar("zonas_criticas", serializadas)
    return {"zonas": serializadas}


