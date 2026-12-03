"""Estrategias de clasificación de riesgo climático: calor extremo y lluvias/huaicos (Patrón Strategy)."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod

from src.models import ErrorValidacionClimatica


class EstrategiaAlerta(ABC):
    """Interfaz abstracta para estrategias de evaluación de riesgos climáticos."""

    @abstractmethod
    def clasificar(self, anomalia: float) -> str:
        """Determina el nivel de alerta térmica correspondiente a una anomalía (°C)."""

    @abstractmethod
    def clasificar_lluvia(
        self,
        precipitacion_acumulada_10d: float,
        precipitacion_max_diaria: float,
    ) -> str:
        """Determina el nivel de riesgo por lluvias extremas, inundaciones o huaicos."""

    @abstractmethod
    def evaluar_riesgo_general(self, nivel_termico: str, nivel_lluvia: str) -> str:
        """Combina el riesgo térmico y pluvial para producir la alerta global."""

    @abstractmethod
    def severidad(self, nivel_alerta: str) -> int:
        """Retorna un entero ordenable (3=Roja, 2=Naranja, 1=Amarilla, 0=Normal)."""


class EstrategiaAlertaClimatica(EstrategiaAlerta):
    """Clasificación integral de alertas climáticas (térmicas + precipitación extrema).

    Umbrales térmicos (anomalía respecto al promedio de la serie):
        - >= 5.0°C -> ALERTA ROJA (Extrema)
        - >= 2.5°C -> ALERTA NARANJA (Alta)
        - >= 1.0°C -> ALERTA AMARILLA (Moderada)
        - <  1.0°C -> NORMAL (Estable)

    Umbrales pluviales (acumulado 10 días / máximo diario 24h):
        - >= 80 mm en 10d o >= 35 mm/día -> ALERTA ROJA (Riesgo Alto de Huaicos/Inundaciones)
        - >= 40 mm en 10d o >= 18 mm/día -> ALERTA NARANJA (Lluvias Intensas / Quebradas)
        - >= 15 mm en 10d o >=  7 mm/día -> ALERTA AMARILLA (Lluvias Moderadas)
        - menor                          -> NORMAL (Sin Riesgo Pluvial)
    """

    ALERTA_ROJA: str = "ALERTA ROJA (Extrema)"
    ALERTA_NARANJA: str = "ALERTA NARANJA (Alta)"
    ALERTA_AMARILLA: str = "ALERTA AMARILLA (Moderada)"
    NORMAL: str = "NORMAL (Estable)"

    LLUVIA_ROJA: str = "ALERTA ROJA (Riesgo Alto de Huaicos/Inundaciones)"
    LLUVIA_NARANJA: str = "ALERTA NARANJA (Lluvias Intensas / Activación de Quebradas)"
    LLUVIA_AMARILLA: str = "ALERTA AMARILLA (Lluvias Moderadas)"
    LLUVIA_NORMAL: str = "NORMAL (Sin Riesgo Pluvial)"

    def __init__(
        self,
        umbral_termico_roja: float = 5.0,
        umbral_termico_naranja: float = 2.5,
        umbral_termico_amarilla: float = 1.0,
        umbral_lluvia_10d_roja: float = 80.0,
        umbral_lluvia_24h_roja: float = 35.0,
        umbral_lluvia_10d_naranja: float = 40.0,
        umbral_lluvia_24h_naranja: float = 18.0,
        umbral_lluvia_10d_amarilla: float = 15.0,
        umbral_lluvia_24h_amarilla: float = 7.0,
    ) -> None:
        self._umbral_termico_roja = umbral_termico_roja
        self._umbral_termico_naranja = umbral_termico_naranja
        self._umbral_termico_amarilla = umbral_termico_amarilla
        self._umbral_lluvia_10d_roja = umbral_lluvia_10d_roja
        self._umbral_lluvia_24h_roja = umbral_lluvia_24h_roja
        self._umbral_lluvia_10d_naranja = umbral_lluvia_10d_naranja
        self._umbral_lluvia_24h_naranja = umbral_lluvia_24h_naranja
        self._umbral_lluvia_10d_amarilla = umbral_lluvia_10d_amarilla
        self._umbral_lluvia_24h_amarilla = umbral_lluvia_24h_amarilla

    @staticmethod
    def _validar_numero(valor: float, nombre: str) -> float:
        if isinstance(valor, bool) or not isinstance(valor, (int, float)):
            raise ErrorValidacionClimatica(
                f"El parámetro '{nombre}' debe ser numérico, se recibió {type(valor).__name__}."
            )
        if not math.isfinite(valor):
            raise ErrorValidacionClimatica(f"El parámetro '{nombre}' debe ser un número finito.")
        return float(valor)

    def clasificar(self, anomalia: float) -> str:
        """Clasifica la anomalía térmica diaria o máxima (°C)."""
        valor = self._validar_numero(anomalia, "anomalia")
        if valor >= self._umbral_termico_roja:
            return self.ALERTA_ROJA
        if valor >= self._umbral_termico_naranja:
            return self.ALERTA_NARANJA
        if valor >= self._umbral_termico_amarilla:
            return self.ALERTA_AMARILLA
        return self.NORMAL

    def clasificar_lluvia(
        self,
        precipitacion_acumulada_10d: float,
        precipitacion_max_diaria: float,
    ) -> str:
        """Evalúa el riesgo por precipitación acumulada e intensidad diaria (huaicos/inundaciones)."""
        acumulada = self._validar_numero(precipitacion_acumulada_10d, "precipitacion_acumulada_10d")
        max_diaria = self._validar_numero(precipitacion_max_diaria, "precipitacion_max_diaria")

        if acumulada >= self._umbral_lluvia_10d_roja or max_diaria >= self._umbral_lluvia_24h_roja:
            return self.LLUVIA_ROJA
        if (
            acumulada >= self._umbral_lluvia_10d_naranja
            or max_diaria >= self._umbral_lluvia_24h_naranja
        ):
            return self.LLUVIA_NARANJA
        if (
            acumulada >= self._umbral_lluvia_10d_amarilla
            or max_diaria >= self._umbral_lluvia_24h_amarilla
        ):
            return self.LLUVIA_AMARILLA
        return self.LLUVIA_NORMAL

    def severidad(self, nivel_alerta: str) -> int:
        """Asigna un nivel numérico de prioridad para ordenamiento y comparación."""
        texto = nivel_alerta.upper()
        if "ROJA" in texto:
            return 3
        if "NARANJA" in texto:
            return 2
        if "AMARILLA" in texto:
            return 1
        return 0

    def evaluar_riesgo_general(self, nivel_termico: str, nivel_lluvia: str) -> str:
        """Combina alerta térmica y pluvial retornando el escenario más crítico."""
        sev_termica = self.severidad(nivel_termico)
        sev_lluvia = self.severidad(nivel_lluvia)

        if sev_lluvia == 0 and sev_termica == 0:
            return self.NORMAL
        if sev_lluvia > sev_termica:
            return nivel_lluvia
        if sev_termica > sev_lluvia:
            return nivel_termico
        # Empate con alerta activa: explicitar riesgo compuesto
        prefijo = nivel_termico.split("(")[0].strip()
        return f"{prefijo} (Riesgo Compuesto: Calor + Lluvias)"
