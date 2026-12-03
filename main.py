"""Verificador CLI del Observatorio Climático Nacional (ODS 13)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from src.analyzer import AnalizadorTendenciaClimatica
from src.evidence_extractor import ErrorExtraccionEvidencia, ExtractorEvidenciaWeb
from src.geocoding_extractor import ErrorGeocodificacion, ExtractorGeocodificacionOpenMeteo
from src.repository import ErrorRepositorioClimatico, RepositorioClimaticoSQLite
from src.strategies import EstrategiaAlertaClimatica
from src.weather_extractor import ErrorExtraccionClima, ExtractorClimaOpenMeteo

RUTA_DB_POR_DEFECTO = Path("data/alerta_climatica.db")


def construir_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Prueba en consola del Observatorio Climático (10 días + proyección 5 días + evidencia real)."
    )
    parser.add_argument(
        "--ciudad",
        required=True,
        help="Ciudad, distrito o región a consultar en vivo (ej. Tumbes, Piura, Catacaos).",
    )
    return parser


def main() -> int:
    args = construir_parser().parse_args()

    estrategia = EstrategiaAlertaClimatica()
    geocodificador = ExtractorGeocodificacionOpenMeteo()
    extractor_clima = ExtractorClimaOpenMeteo(estrategia=estrategia)
    extractor_evidencia = ExtractorEvidenciaWeb()
    analizador = AnalizadorTendenciaClimatica()
    repositorio = RepositorioClimaticoSQLite(ruta_db=RUTA_DB_POR_DEFECTO)

    try:
        resultados = geocodificador.buscar_ciudades(args.ciudad, limite=5, solo_peru=True)
        if not resultados:
            print(f"[ERROR] No se encontraron ubicaciones para '{args.ciudad}'.", file=sys.stderr)
            return 1

        ubicacion = resultados[0]
        resumen = extractor_clima.obtener_serie_climatica(ubicacion)
        diagnostico = analizador.analizar(resumen)
        proy = diagnostico.proyeccion_5d

        noticias = extractor_evidencia.obtener_noticias(ubicacion.nombre, limite=5)
        evidencia = extractor_evidencia.obtener_evidencia_visual(
            ciudad=ubicacion.nombre,
            departamento=ubicacion.departamento,
            es_escenario_lluvia=(
                resumen.precipitacion_acumulada_10d >= 10.0 or proy.lluvia_total_5d >= 10.0
            ),
            noticias=noticias,
            limite=3,
        )

        repositorio.inicializar()
        consulta_id = repositorio.guardar_consulta(resumen)

        print("=" * 92)
        print(f"UBICACIÓN          : {ubicacion.etiqueta_completa} ({ubicacion.latitud:.4f}, {ubicacion.longitud:.4f})")
        print(f"DÍAS SERIE         : {len(resumen.serie_diaria)} (10 observados + {proy.dias_pronostico} proyectados)")
        print(f"ALERTA GENERAL     : {resumen.nivel_alerta_general}")
        print(f"PROYECCIÓN 5 DÍAS  : {proy.lluvia_total_5d:.1f} mm | Pico: {proy.dia_critico_lluvia_mm:.1f} mm ({proy.dia_critico_fecha_es})")
        print(f"RESUMEN PROYECCIÓN : {proy.resumen_proyeccion}")
        print(f"EVIDENCIA VISUAL   : {len(evidencia)} fotografías reales de eventos climáticos")
        for ev in evidencia:
            print(f"  - [{ev.etiqueta_impacto}] {ev.titulo} ({ev.fuente})")
        print(f"NOTICIAS RSS       : {len(noticias)} titulares")
        for n in noticias[:3]:
            print(f"  - [{n.etiqueta_impacto}] ({n.fecha_publicacion}) {n.titulo} — {n.fuente}")
        print(f"PERSISTENCIA       : consulta #{consulta_id} en {repositorio.ruta_db.resolve()}")
        print("=" * 92)
        return 0
    except (
        ErrorGeocodificacion,
        ErrorExtraccionClima,
        ErrorExtraccionEvidencia,
        ErrorRepositorioClimatico,
    ) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
