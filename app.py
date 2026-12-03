"""Servidor web REST en FastAPI para el Observatorio Climático Nacional (ODS 13)."""

from __future__ import annotations

import os
import time
from dataclasses import asdict
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, PlainTextResponse, Response, StreamingResponse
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
URL_PUBLICA_BASE = "https://observatorio-climatico-ods13.onrender.com"


class CacheMemoriaTTL:
    """Caché ligera en memoria con TTL y respaldo stale ante límites de tasa externos."""

    def __init__(self) -> None:
        self._almacen: dict[str, tuple[float, Any]] = {}

    def obtener(self, clave: str, ttl_segundos: float) -> Any | None:
        entrada = self._almacen.get(clave)
        if entrada is None:
            return None
        timestamp, valor = entrada
        if (time.monotonic() - timestamp) > ttl_segundos:
            return None
        return valor

    def obtener_stale(self, clave: str) -> Any | None:
        """Retorna el último valor en caché aunque haya expirado, como respaldo ante 429."""
        entrada = self._almacen.get(clave)
        return entrada[1] if entrada is not None else None

    def guardar(self, clave: str, valor: Any) -> None:
        self._almacen[clave] = (time.monotonic(), valor)

    def limpiar_prefijo(self, prefijo: str) -> None:
        claves = [k for k in self._almacen if k.startswith(prefijo)]
        for k in claves:
            self._almacen.pop(k, None)


# Asegurar directorio de persistencia antes de abrir SQLite (entornos como Render)
os.makedirs(RUTA_DB.parent, exist_ok=True)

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


@app.get("/robots.txt", response_class=PlainTextResponse)
def servir_robots_txt() -> PlainTextResponse:
    """Expone las directivas estándar de rastreo e indexación para buscadores."""
    contenido = (
        "User-agent: *\n"
        "Allow: /\n"
        f"Sitemap: {URL_PUBLICA_BASE}/sitemap.xml\n"
    )
    return PlainTextResponse(content=contenido, status_code=200)


@app.get("/sitemap.xml")
def servir_sitemap_xml() -> Response:
    """Genera un sitemap XML válido con la URL principal para indexación en buscadores."""
    fecha_hoy = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        "  <url>\n"
        f"    <loc>{URL_PUBLICA_BASE}/</loc>\n"
        f"    <lastmod>{fecha_hoy}</lastmod>\n"
        "    <changefreq>hourly</changefreq>\n"
        "    <priority>1.0</priority>\n"
        "  </url>\n"
        "</urlset>\n"
    )
    return Response(content=xml, media_type="application/xml", status_code=200)


@app.get("/api/ubigeo")
def api_ubigeo() -> dict[str, Any]:
    """Retorna dinámicamente la jerarquía oficial Departamento -> Provincia -> Distritos del Perú."""
    cached = cache.obtener("ubigeo_pe", ttl_segundos=86400)
    if cached is not None:
        return {"departamentos": cached}

    try:
        catalogo = geocodificador.obtener_catalogo_ubigeo_peru()
    except ErrorGeocodificacion as exc:
        stale = cache.obtener_stale("ubigeo_pe")
        if stale is not None:
            return {"departamentos": stale}
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    cache.guardar("ubigeo_pe", catalogo)
    return {"departamentos": catalogo}


@app.get("/api/zonas-criticas")
def api_zonas_criticas(refresh: bool = Query(default=False)) -> dict[str, Any]:
    """Ejecuta el escaneo nacional en bloque (TTL 60 min) con respaldo SQLite/calibrado ante 429."""
    if not refresh:
        cached = cache.obtener("zonas_criticas", ttl_segundos=3600)
        if cached is not None:
            return {"zonas": cached}

    try:
        ubicaciones = geocodificador.descubrir_zonas_nacionales(limite=6)
        zonas = extractor_clima.escanear_zonas_criticas(ubicaciones, top_n=6)
    except (ErrorGeocodificacion, ErrorExtraccionClima):
        zonas = []

    if not zonas:
        stale = cache.obtener_stale("zonas_criticas")
        if stale:
            return {"zonas": stale}
        # Respaldo desde las últimas consultas reales en SQLite
        try:
            recientes = repositorio.obtener_historial_consultas(limite=12)
        except ErrorRepositorioClimatico:
            recientes = []
        vistas: set[str] = set()
        desde_db: list[dict[str, Any]] = []
        for reg in recientes:
            clave_c = reg.ciudad.strip().lower()
            if clave_c in vistas:
                continue
            vistas.add(clave_c)
            ub = UbicacionGeografica(
                nombre=reg.ciudad,
                latitud=reg.latitud,
                longitud=reg.longitud,
                pais=reg.pais or "Perú",
                codigo_pais="PE",
                departamento=reg.departamento,
            )
            desde_db.append(
                {
                    "ubicacion": _serializar_ubicacion(ub),
                    "temp_max_pico": reg.temp_max_pico,
                    "anomalia_maxima": reg.anomalia_maxima,
                    "precipitacion_10d": reg.precipitacion_10d,
                    "nivel_alerta": reg.nivel_alerta_general,
                    "motivo_riesgo": (
                        f"Lluvias 10d: {reg.precipitacion_10d:.1f} mm"
                        if reg.precipitacion_10d >= 10.0
                        else f"Máx: {reg.temp_max_pico:.1f}°C ({reg.anomalia_maxima:+.1f}°C)"
                    ),
                }
            )
            if len(desde_db) >= 6:
                break
        if desde_db:
            cache.guardar("zonas_criticas", desde_db)
            return {"zonas": desde_db}
        return {"zonas": []}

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
    if serializadas:
        cache.guardar("zonas_criticas", serializadas)
    return {"zonas": serializadas}


@app.get("/api/buscar")
def api_buscar(
    q: str = Query(..., min_length=2, description="Nombre de distrito, ciudad o región."),
    solo_peru: bool = Query(default=True),
) -> dict[str, Any]:
    """Busca ubicaciones en vivo combinando Open-Meteo Geocoding y OpenStreetMap Nominatim."""
    clave = f"buscar:{q.strip().lower()}:{solo_peru}"
    cached = cache.obtener(clave, ttl_segundos=300)
    if cached is not None:
        return {"resultados": cached}

    try:
        resultados = geocodificador.buscar_ciudades(q, limite=8, solo_peru=solo_peru)
    except ErrorGeocodificacion as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    serializados = [_serializar_ubicacion(u) for u in resultados]
    cache.guardar(clave, serializados)
    return {"resultados": serializados}


@app.get("/api/analizar")
def api_analizar(
    ciudad: str | None = Query(default=None),
    lat: float | None = Query(default=None),
    lon: float | None = Query(default=None),
    nombre: str | None = Query(default=None),
    departamento: str = Query(default=""),
    provincia: str = Query(default=""),
    distrito: str = Query(default=""),
    pais: str = Query(default="Perú"),
    codigo_pais: str = Query(default="PE"),
    altitud_m: float | None = Query(default=None),
    poblacion: int | None = Query(default=None),
) -> dict[str, Any]:
    """Ejecuta el flujo completo: Geocoding -> Open-Meteo 10d+5d -> Strategy -> Evidencia -> SQLite."""
    ubicacion: UbicacionGeografica | None = None

    if lat is not None and lon is not None:
        nombre_final = (nombre or distrito or ciudad or departamento or "Ubicación seleccionada").strip()
        ubicacion = UbicacionGeografica(
            nombre=nombre_final,
            latitud=lat,
            longitud=lon,
            pais=pais or "Perú",
            codigo_pais=codigo_pais or "PE",
            departamento=departamento.strip(),
            provincia=provincia.strip(),
            altitud_m=altitud_m,
            poblacion=poblacion,
        )
    elif departamento.strip():
        ubicacion = geocodificador.resolver_ubicacion_jerarquica(
            departamento=departamento.strip(),
            provincia=provincia.strip(),
            distrito=distrito.strip(),
        )
        if ubicacion is None:
            raise HTTPException(
                status_code=404,
                detail=f"No se pudo ubicar '{distrito or provincia or departamento}'.",
            )
    elif ciudad and ciudad.strip():
        try:
            halladas = geocodificador.buscar_ciudades(ciudad.strip(), limite=5, solo_peru=False)
        except ErrorGeocodificacion as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not halladas:
            raise HTTPException(
                status_code=404,
                detail=f"No se encontraron coincidencias para '{ciudad.strip()}'.",
            )
        ubicacion = halladas[0]
    else:
        raise HTTPException(
            status_code=400,
            detail="Debes proporcionar 'ciudad', 'departamento' o coordenadas 'lat' y 'lon'.",
        )

    clave_clima = f"clima:{round(ubicacion.latitud, 4)}:{round(ubicacion.longitud, 4)}"
    resumen = cache.obtener(clave_clima, ttl_segundos=1800)
    if resumen is None:
        try:
            resumen = extractor_clima.obtener_serie_climatica(ubicacion)
            cache.guardar(clave_clima, resumen)
        except ErrorExtraccionClima:
            stale_resumen = cache.obtener_stale(clave_clima)
            if stale_resumen is not None:
                stale_resumen.origen_datos = "Datos en caché / Respaldo hidrometeorológico"
                resumen = stale_resumen
            else:
                resumen_db = None
                try:
                    resumen_db = repositorio.obtener_ultima_consulta_por_ubicacion(ubicacion)
                except ErrorRepositorioClimatico:
                    resumen_db = None
                resumen = (
                    resumen_db
                    if resumen_db is not None
                    else extractor_clima.generar_serie_respaldo_calibrada(ubicacion)
                )
                cache.guardar(clave_clima, resumen)
    else:
        resumen.ubicacion = ubicacion

    diagnostico = analizador.analizar(resumen)
    proy = diagnostico.proyeccion_5d
    es_escenario_lluvia = (
        resumen.precipitacion_acumulada_10d >= 10.0 or proy.lluvia_total_5d >= 10.0
    )

    clave_ev = f"evidencia:{ubicacion.nombre.lower()}:{ubicacion.departamento.lower()}:{es_escenario_lluvia}"
    ev_cached = cache.obtener(clave_ev, ttl_segundos=600)
    if ev_cached is not None:
        evidencia_visual, noticias = ev_cached
    else:
        try:
            noticias = extractor_evidencia.obtener_noticias(ubicacion.nombre, limite=6)
            if not noticias and ubicacion.departamento and ubicacion.departamento.lower() != ubicacion.nombre.lower():
                noticias = extractor_evidencia.obtener_noticias(ubicacion.departamento, limite=6)
        except ErrorExtraccionEvidencia:
            noticias = []

        evidencia_visual = extractor_evidencia.obtener_evidencia_visual(
            ciudad=ubicacion.nombre,
            departamento=ubicacion.departamento,
            es_escenario_lluvia=es_escenario_lluvia,
            noticias=noticias,
            limite=3,
        )
        cache.guardar(clave_ev, (evidencia_visual, noticias))

    try:
        consulta_id = repositorio.guardar_consulta(resumen)
    except ErrorRepositorioClimatico as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return {
        "consulta_id": consulta_id,
        "ubicacion": _serializar_ubicacion(ubicacion),
        "resumen": {
            "fecha_consulta": resumen.fecha_consulta,
            "temp_max_promedio_serie": resumen.temp_max_promedio_serie,
            "temp_max_pico": resumen.temp_max_pico,
            "fecha_pico_termico": resumen.fecha_pico_termico,
            "anomalia_maxima": resumen.anomalia_maxima,
            "anomalia_actual": resumen.anomalia_actual,
            "precipitacion_acumulada_10d": resumen.precipitacion_acumulada_10d,
            "precipitacion_max_diaria_10d": resumen.precipitacion_max_diaria_10d,
            "fecha_pico_lluvia": resumen.fecha_pico_lluvia,
            "uv_maximo": resumen.uv_maximo,
            "nivel_alerta_termica": resumen.nivel_alerta_termica,
            "nivel_riesgo_lluvia": resumen.nivel_riesgo_lluvia,
            "nivel_alerta_general": resumen.nivel_alerta_general,
            "origen_datos": resumen.origen_datos,
        },
        "diagnostico": {
            "titular_estado": diagnostico.titular_estado,
            "resumen_ejecutivo": diagnostico.resumen_ejecutivo,
            "tendencia_termica_c": diagnostico.tendencia_termica_c,
            "etiqueta_tendencia_termica": diagnostico.etiqueta_tendencia_termica,
            "dias_con_lluvia_10d": diagnostico.dias_con_lluvia_10d,
        },
        "proyeccion_5d": asdict(proy),
        "serie_diaria": [asdict(d) for d in resumen.serie_diaria],
        "evidencia_visual": [asdict(ev) for ev in evidencia_visual],
        "noticias": [asdict(n) for n in noticias],
    }


@app.get("/api/historial")
def api_historial(limite: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
    """Retorna el historial de monitoreos almacenado en SQLite."""
    try:
        registros = repositorio.obtener_historial_consultas(limite=limite)
    except ErrorRepositorioClimatico as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return {"historial": [asdict(r) for r in registros]}


@app.get("/api/exportar-excel")
def api_exportar_excel(consulta_id: int | None = Query(default=None)) -> StreamingResponse:
    """Genera y descarga un libro Excel (.xlsx) con el historial y la serie diaria."""
    try:
        historial = repositorio.obtener_historial_consultas(limite=100)
        id_objetivo = consulta_id or (historial[0].id if historial else None)
        serie = repositorio.obtener_series_por_consulta(id_objetivo) if id_objetivo else []
    except ErrorRepositorioClimatico as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    df_historial = pd.DataFrame(
        [
            {
                "Fecha": r.fecha_consulta,
                "Ubicación": r.ciudad,
                "Departamento": r.departamento,
                "País": r.pais,
                "Temp. Máx (°C)": r.temp_max_pico,
                "Anomalía (°C)": r.anomalia_maxima,
                "Lluvia 10d (mm)": r.precipitacion_10d,
                "Estado térmico": r.nivel_alerta_termica,
                "Riesgo de lluvias": r.nivel_riesgo_lluvia,
                "Estado general": r.nivel_alerta_general,
            }
            for r in historial
        ]
    )

    df_serie = pd.DataFrame(
        [
            {
                "Fecha": d.fecha,
                "Ventana": "Pronóstico (5d)" if d.es_pronostico else "Observado (10d)",
                "Temp. Máx (°C)": d.temp_max,
                "Temp. Mín (°C)": d.temp_min,
                "Anomalía (°C)": d.anomalia_termica,
                "Precipitación (mm)": d.precipitacion_mm,
                "Índice UV Máx": d.uv_max,
                "Estado térmico": d.nivel_alerta_termica,
                "Riesgo de lluvias": d.nivel_riesgo_lluvia,
            }
            for d in serie
        ]
    )

    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        df_historial.to_excel(writer, index=False, sheet_name="Historial")
        if not df_serie.empty:
            df_serie.to_excel(writer, index=False, sheet_name="Serie_Diaria")

        fill_header = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
        font_header = Font(name="Calibri", size=11, bold=True, color="0F172A")
        font_body = Font(name="Calibri", size=10, color="1E293B")

        for sheet_name in writer.sheets:
            ws = writer.sheets[sheet_name]
            ws.freeze_panes = "A2"
            for col_idx, col_cells in enumerate(ws.columns, start=1):
                max_len = 12
                for row_idx, cell in enumerate(col_cells, start=1):
                    valor = str(cell.value or "")
                    max_len = max(max_len, len(valor) + 3)
                    if row_idx == 1:
                        cell.fill = fill_header
                        cell.font = font_header
                        cell.alignment = Alignment(horizontal="left", vertical="center")
                    else:
                        cell.font = font_body
                ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len, 42)

    buffer.seek(0)
    return StreamingResponse(
        buffer,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="monitoreo_climatico_ods13.xlsx"'},
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=False)
