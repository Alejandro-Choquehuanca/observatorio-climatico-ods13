"""Análisis estadístico en vivo, diagnóstico situacional y proyección a 5 días."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from src.models import ResumenClimatico

_DIAS_SEMANA_ES: tuple[str, ...] = (
    "lunes",
    "martes",
    "miércoles",
    "jueves",
    "viernes",
    "sábado",
    "domingo",
)
_MESES_ES: tuple[str, ...] = (
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)


def _formatear_fecha_es(fecha_iso: str) -> str:
    """Convierte YYYY-MM-DD a formato legible en español (ej. 'jueves 4 de diciembre')."""
    try:
        dt = datetime.strptime(fecha_iso, "%Y-%m-%d")
        return f"{_DIAS_SEMANA_ES[dt.weekday()]} {dt.day} de {_MESES_ES[dt.month - 1]}"
    except ValueError:
        return fecha_iso


@dataclass(frozen=True)
class ProyeccionCincoDias:
    """Evaluación meteorológica explícita para los próximos 5 días."""

    dias_pronostico: int
    lluvia_total_5d: float
    dia_critico_fecha_iso: str
    dia_critico_fecha_es: str
    dia_critico_lluvia_mm: float
    temp_max_proyectada: float
    temp_min_proyectada: float
    temp_max_promedio_5d: float
    tendencia_termica_5d: str
    nivel_alerta_preventiva: str
    resumen_proyeccion: str


@dataclass(frozen=True)
class DiagnosticoClimatico:
    """Resumen interpretativo y métricas derivadas dinámicamente de la serie."""

    titular_estado: str
    resumen_ejecutivo: str
    tendencia_termica_c: float
    etiqueta_tendencia_termica: str
    dias_con_lluvia_10d: int
    precipitacion_pronostico_5d: float
    temp_max_pronostico_5d: float
    proyeccion_5d: ProyeccionCincoDias


class AnalizadorTendenciaClimatica:
    """Calcula tendencias reales y construye proyecciones dinámicas sin textos hardcodeados."""

    def analizar(self, resumen: ResumenClimatico) -> DiagnosticoClimatico:
        """Evalúa los últimos 10 días observados y los próximos 5 días proyectados."""
        serie = resumen.serie_diaria
        historicos = [d for d in serie if not d.es_pronostico] or serie
        pronostico = [d for d in serie if d.es_pronostico]

        # 1. Tendencia térmica reciente (segunda mitad vs primera mitad del periodo observado)
        punto_corte = max(1, len(historicos) // 2)
        tramo_inicial = historicos[:punto_corte]
        tramo_reciente = historicos[punto_corte:] or historicos

        prom_inicial = sum(d.temp_max for d in tramo_inicial) / len(tramo_inicial)
        prom_reciente = sum(d.temp_max for d in tramo_reciente) / len(tramo_reciente)
        tendencia_termica = round(prom_reciente - prom_inicial, 2)

        if tendencia_termica >= 0.8:
            etiqueta_tendencia = f"Ascenso térmico ({tendencia_termica:+.1f} °C)"
        elif tendencia_termica <= -0.8:
            etiqueta_tendencia = f"Descenso térmico ({tendencia_termica:+.1f} °C)"
        else:
            etiqueta_tendencia = f"Régimen estable ({tendencia_termica:+.1f} °C)"

        dias_con_lluvia = sum(1 for d in historicos if d.precipitacion_mm >= 1.0)
        zona = self._describir_zona(resumen)

        # 2. Proyección explícita de los próximos 5 días
        proyeccion = self._construir_proyeccion_5d(zona, resumen, pronostico, historicos)

        # 3. Titular y resumen situacional de los últimos 10 días
        titular = self._construir_titular(resumen, tendencia_termica, proyeccion.lluvia_total_5d)
        oraciones: list[str] = []

        if resumen.anomalia_maxima >= 2.5 and tendencia_termica >= 0.8:
            oraciones.append(
                f"En {zona} se observa un incremento sostenido de temperatura ({tendencia_termica:+.1f} °C "
                f"en las últimas jornadas), con un máximo de {resumen.temp_max_pico:.1f} °C el "
                f"{_formatear_fecha_es(resumen.fecha_pico_termico)} ({resumen.anomalia_maxima:+.1f} °C sobre la media)."
            )
        elif resumen.anomalia_maxima >= 2.5:
            oraciones.append(
                f"En {zona} se registró un episodio de calor relevante de {resumen.temp_max_pico:.1f} °C el "
                f"{_formatear_fecha_es(resumen.fecha_pico_termico)} ({resumen.anomalia_maxima:+.1f} °C sobre el promedio de "
                f"{resumen.temp_max_promedio_serie:.1f} °C), seguido de "
                f"{'un descenso térmico de ' + f'{abs(tendencia_termica):.1f} °C' if tendencia_termica <= -0.8 else 'valores estables'}."
            )
        elif tendencia_termica >= 0.8:
            oraciones.append(
                f"En {zona} las temperaturas máximas muestran un aumento gradual ({tendencia_termica:+.1f} °C), "
                f"alcanzando hasta {resumen.temp_max_pico:.1f} °C en la ventana observada."
            )
        elif tendencia_termica <= -0.8:
            oraciones.append(
                f"En {zona} las máximas descendieron {abs(tendencia_termica):.1f} °C en los días recientes, "
                f"ubicándose en torno a {resumen.temp_max_promedio_serie:.1f} °C."
            )
        else:
            oraciones.append(
                f"En {zona} el comportamiento térmico se mantuvo sin variaciones abruptas alrededor de "
                f"{resumen.temp_max_promedio_serie:.1f} °C (pico de {resumen.temp_max_pico:.1f} °C)."
            )

        if resumen.precipitacion_acumulada_10d >= 80.0 or resumen.precipitacion_max_diaria_10d >= 35.0:
            oraciones.append(
                f"En el balance hídrico de 10 días se acumularon {resumen.precipitacion_acumulada_10d:.1f} mm "
                f"en {dias_con_lluvia} jornadas, con un máximo diario de {resumen.precipitacion_max_diaria_10d:.1f} mm el "
                f"{_formatear_fecha_es(resumen.fecha_pico_lluvia)}, nivel compatible con saturación de suelos, "
                f"aniegos y activación de quebradas."
            )
        elif resumen.precipitacion_acumulada_10d >= 40.0 or resumen.precipitacion_max_diaria_10d >= 18.0:
            oraciones.append(
                f"Se registraron lluvias intensas que acumulan {resumen.precipitacion_acumulada_10d:.1f} mm en 10 días "
                f"(pico de {resumen.precipitacion_max_diaria_10d:.1f} mm el {_formatear_fecha_es(resumen.fecha_pico_lluvia)}), "
                f"requiriendo seguimiento de drenajes y cauces."
            )
        elif resumen.precipitacion_acumulada_10d >= 10.0:
            oraciones.append(
                f"Las lluvias acumuladas suman {resumen.precipitacion_acumulada_10d:.1f} mm en {dias_con_lluvia} días, "
                f"dentro de un rango moderado."
            )
        elif resumen.precipitacion_acumulada_10d > 0:
            oraciones.append(
                f"Las precipitaciones han sido débiles ({resumen.precipitacion_acumulada_10d:.1f} mm en 10 días), "
                f"sin acumulación crítica."
            )
        else:
            oraciones.append(
                "No se han registrado lluvias en los últimos 10 días, manteniéndose condiciones predominantemente secas."
            )

        return DiagnosticoClimatico(
            titular_estado=titular,
            resumen_ejecutivo=" ".join(oraciones),
            tendencia_termica_c=tendencia_termica,
            etiqueta_tendencia_termica=etiqueta_tendencia,
            dias_con_lluvia_10d=dias_con_lluvia,
            precipitacion_pronostico_5d=proyeccion.lluvia_total_5d,
            temp_max_pronostico_5d=proyeccion.temp_max_proyectada,
            proyeccion_5d=proyeccion,
        )

    def _construir_proyeccion_5d(
        self,
        zona: str,
        resumen: ResumenClimatico,
        pronostico: list,
        historicos: list,
    ) -> ProyeccionCincoDias:
        ventana = pronostico if pronostico else historicos[-3:]
        n_dias = len(ventana)
        lluvia_total = round(sum(d.precipitacion_mm for d in ventana), 1)
        dia_critico = max(ventana, key=lambda d: d.precipitacion_mm)
        temp_max_proy = round(max(d.temp_max for d in ventana), 1)
        temp_min_proy = round(min(d.temp_min for d in ventana), 1)
        temp_prom_5d = round(sum(d.temp_max for d in ventana) / n_dias, 1)

        dif_termica = round(temp_prom_5d - resumen.temp_max_promedio_serie, 2)
        if dif_termica >= 0.8:
            tendencia_txt = f"en ascenso ({dif_termica:+.1f} °C sobre la media reciente)"
        elif dif_termica <= -0.8:
            tendencia_txt = f"en descenso ({dif_termica:+.1f} °C bajo la media reciente)"
        else:
            tendencia_txt = "estable respecto a los últimos 10 días"

        fecha_crit_es = _formatear_fecha_es(dia_critico.fecha)
        anomalia_proy_max = max(d.anomalia_termica for d in ventana)

        if lluvia_total >= 50.0 or dia_critico.precipitacion_mm >= 25.0:
            nivel_prev = "ALERTA PREVENTIVA ALTA (Lluvias intensas / quebradas)"
            clausula_lluvia = (
                f"Se proyectan {lluvia_total:.1f} mm acumulados en los próximos {n_dias} días con pico crítico "
                f"el {fecha_crit_es} ({dia_critico.precipitacion_mm:.1f} mm); alta probabilidad de aniegos, "
                f"crecida de ríos y activación de quebradas."
            )
            recomendacion = (
                "Se recomienda a autoridades y población asegurar sistemas de drenaje, evitar cruzar "
                "quebradas activas y mantener activos los planes locales de respuesta."
            )
        elif lluvia_total >= 20.0 or dia_critico.precipitacion_mm >= 10.0:
            nivel_prev = "VIGILANCIA PREVENTIVA MODERADA (Precipitaciones)"
            clausula_lluvia = (
                f"Se estiman {lluvia_total:.1f} mm acumulados en los próximos {n_dias} días, con mayor "
                f"concentración el {fecha_crit_es} ({dia_critico.precipitacion_mm:.1f} mm)."
            )
            recomendacion = (
                "Se sugiere monitoreo preventivo de escorrentías, vías vulnerables y cauces locales."
            )
        elif anomalia_proy_max >= 2.5 or temp_max_proy >= 35.0:
            nivel_prev = "VIGILANCIA PREVENTIVA POR CALOR Y RADIACIÓN"
            clausula_lluvia = (
                f"Las lluvias proyectadas serán bajas ({lluvia_total:.1f} mm en {n_dias} días), "
                f"predominando condiciones secas."
            )
            recomendacion = (
                "Se recomienda hidratación constante, reducir exposición solar directa entre las 10:00 y 16:00 "
                "y vigilar estrés térmico en población vulnerable y cultivos."
            )
        else:
            nivel_prev = "MONITOREO REGULAR (Sin eventos críticos proyectados)"
            if lluvia_total > 0:
                clausula_lluvia = (
                    f"Se prevén lluvias ligeras de {lluvia_total:.1f} mm en los próximos {n_dias} días "
                    f"(máximo de {dia_critico.precipitacion_mm:.1f} mm el {fecha_crit_es})."
                )
            else:
                clausula_lluvia = (
                    f"No se proyectan precipitaciones relevantes durante los próximos {n_dias} días (0.0 mm)."
                )
            recomendacion = (
                "Condiciones favorables para actividades cotidianas; mantener protección solar habitual."
            )

        resumen_proyeccion = (
            f"Para {zona}: {clausula_lluvia} En el plano térmico, se esperan máximas de hasta "
            f"{temp_max_proy:.1f} °C y mínimas de {temp_min_proy:.1f} °C, con tendencia {tendencia_txt}. "
            f"{recomendacion}"
        )

        return ProyeccionCincoDias(
            dias_pronostico=n_dias,
            lluvia_total_5d=lluvia_total,
            dia_critico_fecha_iso=dia_critico.fecha,
            dia_critico_fecha_es=fecha_crit_es,
            dia_critico_lluvia_mm=round(dia_critico.precipitacion_mm, 1),
            temp_max_proyectada=temp_max_proy,
            temp_min_proyectada=temp_min_proy,
            temp_max_promedio_5d=temp_prom_5d,
            tendencia_termica_5d=tendencia_txt,
            nivel_alerta_preventiva=nivel_prev,
            resumen_proyeccion=resumen_proyeccion,
        )

    @staticmethod
    def _describir_zona(resumen: ResumenClimatico) -> str:
        u = resumen.ubicacion
        if u.departamento and u.departamento.lower() != u.nombre.lower():
            return f"{u.nombre} ({u.departamento})"
        return u.nombre

    @staticmethod
    def _construir_titular(
        resumen: ResumenClimatico,
        tendencia_termica: float,
        lluvia_5d: float,
    ) -> str:
        if resumen.precipitacion_acumulada_10d >= 80.0 or resumen.precipitacion_max_diaria_10d >= 35.0:
            return "Riesgo hidrológico alto por lluvias acumuladas y posible activación de quebradas"
        if resumen.anomalia_maxima >= 5.0:
            return "Episodio extremo de anomalía térmica registrado en la ventana reciente"
        if resumen.precipitacion_acumulada_10d >= 40.0 or resumen.precipitacion_max_diaria_10d >= 18.0:
            return "Precipitaciones intensas recientes con vigilancia hidrológica recomendada"
        if resumen.anomalia_maxima >= 2.5 or tendencia_termica >= 1.2:
            return "Incremento térmico significativo respecto al promedio del periodo"
        if lluvia_5d >= 30.0:
            return "Condiciones recientes moderadas con incremento relevante de lluvias proyectado"
        return "Condiciones atmosféricas dentro de rangos moderados o estables"
