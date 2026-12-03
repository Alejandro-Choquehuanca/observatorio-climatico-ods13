"""Extracción en vivo de noticias y evidencia fotográfica real de impactos climáticos."""

from __future__ import annotations

import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from abc import ABC, abstractmethod
from datetime import datetime
from email.utils import parsedate_to_datetime
from html import unescape
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote_plus, urlencode
from urllib.request import Request, urlopen

from src.models import EvidenciaVisual, NoticiaEvidencia
from src.weather_extractor import obtener_zona_horaria_lima


class ErrorExtraccionEvidencia(RuntimeError):
    """Excepción lanzada ante fallos al recuperar evidencia web de impactos climáticos."""


class ExtractorEvidencia(ABC):
    """Interfaz abstracta para fuentes de noticias y evidencia visual de eventos climáticos."""

    @abstractmethod
    def obtener_noticias(self, ciudad: str, limite: int = 6) -> list[NoticiaEvidencia]:
        """Recupera titulares recientes sobre consecuencias climáticas para la zona."""

    @abstractmethod
    def obtener_evidencia_visual(
        self,
        ciudad: str,
        departamento: str = "",
        es_escenario_lluvia: bool = True,
        noticias: list[NoticiaEvidencia] | None = None,
        limite: int = 3,
    ) -> list[EvidenciaVisual]:
        """Retorna fotografías reales de consecuencias climáticas (nunca fotos turísticas)."""


class ExtractorEvidenciaWeb(ExtractorEvidencia):
    """Extrae evidencia real desde Google News RSS (media/enclosure/og:image) y Wikimedia Commons."""

    URL_GOOGLE_NEWS_RSS: str = (
        "https://news.google.com/rss/search?q={query}&hl=es-419&gl=PE&ceid=PE:es-419"
    )
    URL_COMMONS_API: str = "https://commons.wikimedia.org/w/api.php"
    USER_AGENT: str = (
        "ObservatorioClimaticoODS13/4.0 (Python urllib; monitoreo-hidrometeorologico-peru)"
    )

    _DOMINIOS_LOGO_EXCLUIDOS: tuple[str, ...] = (
        "lh3.googleusercontent.com",
        "gstatic.com",
        "news.google.com",
        "google.com/images",
        "favicon",
        "logo",
        "placeholder",
        "default-image",
    )

    _PALABRAS_EVENTO_CLIMATICO: tuple[str, ...] = (
        "inundac",
        "flood",
        "flooding",
        "lluvia",
        "rain",
        "huaico",
        "huayco",
        "desborde",
        "overflow",
        "tormenta",
        "storm",
        "sequia",
        "sequía",
        "drought",
        "incendio",
        "wildfire",
        "fire",
        "desastre",
        "disaster",
        "emergencia",
        "emergency",
        "aluvion",
        "aluvión",
        "deslizamiento",
        "landslide",
        "crecida",
        "riada",
        "aniego",
        "el nino",
        "el niño",
        "yaku",
        "fenomeno",
        "fenómeno",
        "calor",
        "heatwave",
        "barro",
        "lodo",
        "evacuacion",
        "evacuación",
    )

    _PALABRAS_EXCLUIDAS_ARCHIVO: tuple[str, ...] = (
        "escudo",
        "bandera",
        "flag",
        "coat_of_arms",
        "mapa",
        "map_",
        "_map",
        "dailymap",
        "situation",
        "chart",
        "graph",
        "diagram",
        "logo",
        "icon",
        "sello",
        "turismo",
        "hotel",
        "museo",
        "statue",
        "monumento",
        "catedral",
        "iglesia",
        "panes",
        "conferencia",
        "reunion",
        "reunión",
        "ministro",
        "ceremonia",
    )

    def __init__(self, timeout_segundos: float = 9.0) -> None:
        if timeout_segundos <= 0:
            raise ValueError("El parámetro 'timeout_segundos' debe ser positivo.")
        self._timeout_segundos = timeout_segundos

    def _solicitar_texto(self, url: str, timeout: float | None = None) -> str:
        solicitud = Request(
            url,
            headers={
                "User-Agent": self.USER_AGENT,
                "Accept-Language": "es-PE,es;q=0.9",
            },
        )
        with urlopen(solicitud, timeout=timeout or self._timeout_segundos) as respuesta:
            return respuesta.read().decode("utf-8", errors="replace")

    @staticmethod
    def _normalizar(texto: str) -> str:
        sin_tildes = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
        return re.sub(r"\s+", " ", sin_tildes).strip().lower()

    @staticmethod
    def _limpiar_html(texto: str) -> str:
        sin_tags = re.sub(r"<[^>]+>", " ", texto)
        return re.sub(r"\s+", " ", unescape(sin_tags)).strip()

    @staticmethod
    def _parsear_fecha_rss(fecha_cruda: str) -> tuple[datetime | None, str]:
        if not fecha_cruda:
            return None, "Fecha reciente"
        try:
            dt = parsedate_to_datetime(fecha_cruda)
            dt_lima = dt.astimezone(obtener_zona_horaria_lima())
            return dt_lima, dt_lima.strftime("%Y-%m-%d %H:%M")
        except (TypeError, ValueError):
            return None, fecha_cruda.strip()

    @classmethod
    def clasificar_impacto(cls, texto: str) -> str:
        """Asigna una etiqueta concisa de impacto climático basada en el reporte real."""
        t = cls._normalizar(texto)
        if any(k in t for k in ("huaico", "huayco", "deslizamiento", "quebrada", "aluvion", "landslide")):
            return "Activación de quebradas / Huaico"
        if any(k in t for k in ("desborde", "caudal", "crecida", "rio ", "riada", "overflow")):
            return "Desborde de río"
        if any(k in t for k in ("inundac", "aniego", "flood", "colapso", "drenaje")):
            return "Inundación urbana"
        if any(k in t for k in ("ola de calor", "calor extremo", "bochorno", "temperatura record", "heatwave")):
            return "Ola de calor"
        if any(k in t for k in ("sequia", "deficit hidrico", "incendio", "drought", "wildfire")):
            return "Sequía / Estrés hídrico"
        if any(k in t for k in ("lluvia", "precipitac", "tormenta", "descargas electricas", "rain", "storm")):
            return "Emergencia pluvial"
        return "Alerta climática"

    @classmethod
    def _es_url_imagen_valida(cls, url: str) -> bool:
        if not url or not url.startswith(("http://", "https://")):
            return False
        u = url.lower()
        if any(dom in u for dom in cls._DOMINIOS_LOGO_EXCLUIDOS):
            return False
        return True

    def _extraer_imagen_de_item_rss(self, item: ET.Element) -> str | None:
        """Busca imágenes en <media:content>, <media:thumbnail>, <enclosure> o <description>."""
        for nodo in item.iter():
            tag_local = nodo.tag.split("}")[-1].lower()
            if tag_local in {"content", "thumbnail"}:
                url = (nodo.attrib.get("url") or "").strip()
                if self._es_url_imagen_valida(url):
                    return url
            elif tag_local == "enclosure":
                tipo = (nodo.attrib.get("type") or "").lower()
                url = (nodo.attrib.get("url") or "").strip()
                if ("image" in tipo or url.split("?")[0].lower().endswith((".jpg", ".jpeg", ".png", ".webp"))) and self._es_url_imagen_valida(url):
                    return url

        descripcion = item.findtext("description") or ""
        coincidencia_img = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', descripcion, flags=re.IGNORECASE)
        if coincidencia_img:
            url = unescape(coincidencia_img.group(1)).strip()
            if self._es_url_imagen_valida(url):
                return url
        return None

    def _extraer_og_image_ligero(self, url_articulo: str) -> str | None:
        """Scraping ligero de metadatos og:image/twitter:image con timeout breve."""
        if not url_articulo or "news.google.com" in url_articulo:
            # Evitar redirects bloqueados por consentimiento JS de news.google.com que devuelven solo su logo
            return None
        try:
            html = self._solicitar_texto(url_articulo, timeout=2.5)[:65000]
        except (HTTPError, URLError, TimeoutError):
            return None

        patrones = (
            r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']',
            r'<meta[^>]+name=["\']twitter:image["\'][^>]+content=["\']([^"\']+)["\']',
        )
        for patron in patrones:
            match = re.search(patron, html, flags=re.IGNORECASE)
            if match:
                candidata = unescape(match.group(1)).strip()
                if self._es_url_imagen_valida(candidata):
                    return candidata
        return None

    def obtener_noticias(self, ciudad: str, limite: int = 6) -> list[NoticiaEvidencia]:
        """Consulta Google News RSS de emergencias climáticas y clasifica cada reporte."""
        termino_ciudad = ciudad.strip()
        if not termino_ciudad:
            return []

        consulta = (
            f"{termino_ciudad} inundacion OR lluvias OR huaico OR emergencia OR \"ola de calor\" Peru"
        )
        url = self.URL_GOOGLE_NEWS_RSS.format(query=quote_plus(consulta))

        try:
            xml_crudo = self._solicitar_texto(url)
            raiz = ET.fromstring(xml_crudo)
        except (URLError, TimeoutError) as exc:
            raise ErrorExtraccionEvidencia(
                f"No se pudieron consultar reportes recientes para '{ciudad}': {exc}"
            ) from exc
        except ET.ParseError as exc:
            raise ErrorExtraccionEvidencia(
                f"Error al interpretar los reportes RSS para '{ciudad}': {exc}"
            ) from exc

        noticias_con_fecha: list[tuple[datetime, NoticiaEvidencia]] = []
        noticias_sin_fecha: list[NoticiaEvidencia] = []

        for item in raiz.findall("./channel/item"):
            titulo_bruto = (item.findtext("title") or "").strip()
            enlace = (item.findtext("link") or "").strip()
            pub_date_raw = (item.findtext("pubDate") or "").strip()
            elemento_fuente = item.find("source")
            fuente = (
                (elemento_fuente.text or "").strip()
                if elemento_fuente is not None
                else "Prensa nacional"
            )

            if not titulo_bruto or not enlace:
                continue

            sufijo = f" - {fuente}"
            titulo_limpio = (
                titulo_bruto[: -len(sufijo)].strip()
                if fuente and titulo_bruto.endswith(sufijo)
                else titulo_bruto
            )

            url_imagen = self._extraer_imagen_de_item_rss(item)
            if url_imagen is None and len(noticias_con_fecha) < 3:
                url_imagen = self._extraer_og_image_ligero(enlace)

            etiqueta = self.clasificar_impacto(titulo_limpio)
            dt_orden, fecha_legible = self._parsear_fecha_rss(pub_date_raw)
            noticia = NoticiaEvidencia(
                titulo=titulo_limpio,
                fecha_publicacion=fecha_legible,
                fuente=fuente or "Prensa nacional",
                enlace=enlace,
                etiqueta_impacto=etiqueta,
                url_imagen=url_imagen,
            )
            if dt_orden is not None:
                noticias_con_fecha.append((dt_orden, noticia))
            else:
                noticias_sin_fecha.append(noticia)

        noticias_con_fecha.sort(key=lambda par: par[0], reverse=True)
        ordenadas = [noticia for _, noticia in noticias_con_fecha] + noticias_sin_fecha
        return ordenadas[:limite]

