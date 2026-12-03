"""Geocodificación dinámica y catálogo territorial oficial del Perú (Ubigeo + Nominatim + Open-Meteo)."""

from __future__ import annotations

import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from abc import ABC, abstractmethod
from typing import Any
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from src.models import ErrorValidacionClimatica, UbicacionGeografica


class ErrorGeocodificacion(RuntimeError):
    """Excepción lanzada ante fallos en la búsqueda o resolución geográfica."""


class ExtractorGeocodificacion(ABC):
    """Interfaz abstracta para servicios de geocodificación y descubrimiento territorial."""

    @abstractmethod
    def buscar_ciudades(
        self,
        consulta: str,
        limite: int = 8,
        solo_peru: bool = False,
    ) -> list[UbicacionGeografica]:
        """Busca dinámicamente distritos, ciudades o regiones por texto libre."""

    @abstractmethod
    def obtener_catalogo_ubigeo_peru(self) -> dict[str, dict[str, list[str]]]:
        """Obtiene dinámicamente la jerarquía Departamento -> Provincia -> Distritos del Perú."""

    @abstractmethod
    def resolver_ubicacion_jerarquica(
        self,
        departamento: str,
        provincia: str = "",
        distrito: str = "",
    ) -> UbicacionGeografica | None:
        """Resuelve coordenadas exactas para una selección Departamento/Provincia/Distrito."""

    @abstractmethod
    def descubrir_zonas_nacionales(self, limite: int = 10) -> list[UbicacionGeografica]:
        """Descubre dinámicamente zonas peruanas de monitoreo sin listas hardcodeadas."""


class ExtractorGeocodificacionOpenMeteo(ExtractorGeocodificacion):
    """Resuelve distritos, provincias y regiones combinando Ubigeo INEI, Nominatim y Open-Meteo."""

    URL_GEOCODING_API: str = "https://geocoding-api.open-meteo.com/v1/search"
    URL_NOMINATIM_API: str = "https://nominatim.openstreetmap.org/search"
    URL_UBIGEO_PERU: str = (
        "https://raw.githubusercontent.com/CONCYTEC/ubigeo-peru/master/"
        "equivalencia-ubigeos-oti-concytec.json"
    )
    URL_WIKIPEDIA_API: str = "https://es.wikipedia.org/w/api.php"
    URL_RSS_CLIMA_PERU: str = (
        "https://news.google.com/rss/search?"
        "q=SENAMHI+OR+lluvias+OR+calor+OR+huaico+Peru&hl=es-419&gl=PE&ceid=PE:es-419"
    )
    USER_AGENT: str = "MonitoreoClimaticoODS13/3.2 (Python urllib; contacto: monitoreo-ods13@peru.edu)"

    _CATEGORIAS_NOMINATIM_VALIDAS: frozenset[str] = frozenset({"boundary", "place"})
    _PREPOSICIONES_MINUSCULAS: frozenset[str] = frozenset(
        {"de", "del", "la", "las", "los", "y", "el", "en", "san", "santa"}
    )

    def __init__(self, timeout_segundos: float = 10.0) -> None:
        if timeout_segundos <= 0:
            raise ValueError("El parámetro 'timeout_segundos' debe ser positivo.")
        self._timeout_segundos = timeout_segundos

    def _solicitar_texto(self, url: str) -> str:
        solicitud = Request(
            url,
            headers={
                "User-Agent": self.USER_AGENT,
                "Accept-Language": "es-PE,es;q=0.9",
            },
        )
        with urlopen(solicitud, timeout=self._timeout_segundos) as respuesta:
            return respuesta.read().decode("utf-8", errors="replace")

    @staticmethod
    def _normalizar_texto(texto: str) -> str:
        sin_tildes = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
        return re.sub(r"\s+", " ", sin_tildes).strip().lower()

    @classmethod
    def _formatear_nombre_propio(cls, texto: str) -> str:
        palabras = texto.strip().lower().split()
        if not palabras:
            return ""
        resultado: list[str] = []
        for idx, palabra in enumerate(palabras):
            if idx > 0 and palabra in {"de", "del", "la", "las", "los", "y", "el", "en"}:
                resultado.append(palabra)
            else:
                resultado.append(palabra.capitalize())
        return " ".join(resultado)

    @staticmethod
    def _limpiar_departamento(valor: str) -> str:
        texto = valor.strip()
        for prefijo in ("Departamento de ", "Región de ", "Región ", "Gobierno Regional de "):
            if texto.startswith(prefijo):
                return texto[len(prefijo) :].strip()
        return texto

    def obtener_catalogo_ubigeo_peru(self) -> dict[str, dict[str, list[str]]]:
        """Descarga la estructura oficial INEI/CONCYTEC: Departamento -> Provincia -> Distritos."""
        try:
            datos: Any = json.loads(self._solicitar_texto(self.URL_UBIGEO_PERU))
        except (URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise ErrorGeocodificacion(
                f"No se pudo cargar el catálogo territorial del Perú: {exc}"
            ) from exc

        if not isinstance(datos, list):
            return {}

        catalogo_sets: dict[str, dict[str, set[str]]] = {}
        for fila in datos:
            if not isinstance(fila, dict):
                continue
            dep = self._formatear_nombre_propio(str(fila.get("desc_dep_inei") or ""))
            prov = self._formatear_nombre_propio(str(fila.get("desc_prov_inei") or ""))
            dist = self._formatear_nombre_propio(str(fila.get("desc_ubigeo_inei") or ""))
            if not (dep and prov and dist):
                continue
            catalogo_sets.setdefault(dep, {}).setdefault(prov, set()).add(dist)

        catalogo_ordenado: dict[str, dict[str, list[str]]] = {}
        for dep in sorted(catalogo_sets):
            catalogo_ordenado[dep] = {
                prov: sorted(distritos)
                for prov, distritos in sorted(catalogo_sets[dep].items())
            }
        return catalogo_ordenado

    def _buscar_en_open_meteo(
        self,
        termino: str,
        cantidad: int,
        solo_peru: bool,
    ) -> list[UbicacionGeografica]:
        parametros = urlencode(
            {
                "name": termino,
                "count": max(cantidad, 10),
                "language": "es",
                "format": "json",
            }
        )
        url = f"{self.URL_GEOCODING_API}?{parametros}"
        datos: Any = json.loads(self._solicitar_texto(url))

        resultados_crudos = datos.get("results") if isinstance(datos, dict) else None
        if not isinstance(resultados_crudos, list):
            return []

        ubicaciones: list[UbicacionGeografica] = []
        for item in resultados_crudos:
            if not isinstance(item, dict):
                continue
            codigo_pais = str(item.get("country_code") or "").upper()
            if solo_peru and codigo_pais != "PE":
                continue

            altitud = item.get("elevation")
            poblacion = item.get("population")
            try:
                ubicaciones.append(
                    UbicacionGeografica(
                        nombre=str(item["name"]).strip(),
                        latitud=float(item["latitude"]),
                        longitud=float(item["longitude"]),
                        pais=str(item.get("country") or "").strip(),
                        codigo_pais=codigo_pais,
                        departamento=self._limpiar_departamento(str(item.get("admin1") or "")),
                        provincia=str(item.get("admin2") or "").strip(),
                        altitud_m=float(altitud) if isinstance(altitud, (int, float)) else None,
                        poblacion=int(poblacion) if isinstance(poblacion, (int, float)) else None,
                    )
                )
            except (KeyError, TypeError, ValueError, ErrorValidacionClimatica):
                continue
        return ubicaciones

    def _buscar_en_nominatim(
        self,
        termino: str,
        limite: int,
        solo_peru: bool,
    ) -> list[UbicacionGeografica]:
        """Consulta OpenStreetMap Nominatim para resolver distritos y localidades exactas."""
        params: dict[str, Any] = {
            "q": termino,
            "format": "jsonv2",
            "addressdetails": 1,
            "limit": max(limite, 8),
            "accept-language": "es",
        }
        if solo_peru:
            params["countrycodes"] = "pe"

        url = f"{self.URL_NOMINATIM_API}?{urlencode(params)}"
        datos: Any = json.loads(self._solicitar_texto(url))
        if not isinstance(datos, list):
            return []

        ubicaciones: list[UbicacionGeografica] = []
        for item in datos:
            if not isinstance(item, dict):
                continue
            categoria = str(item.get("category") or "").lower()
            if categoria and categoria not in self._CATEGORIAS_NOMINATIM_VALIDAS:
                continue

            direccion = item.get("address") if isinstance(item.get("address"), dict) else {}
            codigo_pais = str(direccion.get("country_code") or "").upper()
            if solo_peru and codigo_pais != "PE":
                continue

            nombre = str(
                item.get("name")
                or direccion.get("city_district")
                or direccion.get("suburb")
                or direccion.get("municipality")
                or direccion.get("town")
                or direccion.get("village")
                or direccion.get("city")
                or ""
            ).strip()
            if not nombre:
                continue

            provincia = str(
                direccion.get("county")
                or direccion.get("city")
                or direccion.get("region")
                or ""
            ).strip()
            departamento = self._limpiar_departamento(
                str(direccion.get("state") or direccion.get("region") or provincia)
            )
            pais = str(direccion.get("country") or ("Perú" if codigo_pais == "PE" else "")).strip()

            try:
                ubicaciones.append(
                    UbicacionGeografica(
                        nombre=nombre,
                        latitud=float(item["lat"]),
                        longitud=float(item["lon"]),
                        pais=pais,
                        codigo_pais=codigo_pais,
                        departamento=departamento,
                        provincia=provincia if provincia.lower() != nombre.lower() else "",
                        altitud_m=None,
                        poblacion=None,
                    )
                )
            except (KeyError, TypeError, ValueError, ErrorValidacionClimatica):
                continue

        return ubicaciones

    def resolver_ubicacion_jerarquica(
        self,
        departamento: str,
        provincia: str = "",
        distrito: str = "",
    ) -> UbicacionGeografica | None:
        """Resuelve coordenadas exactas para un Departamento, Provincia y Distrito seleccionados."""
        dep = departamento.strip()
        prov = provincia.strip()
        dist = distrito.strip()

        nombre_objetivo = dist or prov or dep
        if not nombre_objetivo:
            return None

        consultas_nominatim: list[str] = []
        if dist and prov and dep:
            consultas_nominatim.append(f"{dist}, {prov}, {dep}, Perú")
            consultas_nominatim.append(f"Distrito de {dist}, {dep}, Perú")
        elif prov and dep:
            consultas_nominatim.append(f"{prov}, {dep}, Perú")
        else:
            consultas_nominatim.append(f"{dep}, Perú")

        mejor: UbicacionGeografica | None = None
        for consulta in consultas_nominatim:
            try:
                hallados = self._buscar_en_nominatim(consulta, limite=3, solo_peru=True)
            except (URLError, TimeoutError, json.JSONDecodeError):
                continue
            if hallados:
                base = hallados[0]
                mejor = UbicacionGeografica(
                    nombre=nombre_objetivo,
                    latitud=base.latitud,
                    longitud=base.longitud,
                    pais="Perú",
                    codigo_pais="PE",
                    departamento=dep or base.departamento,
                    provincia=prov or base.provincia,
                    altitud_m=base.altitud_m,
                    poblacion=base.poblacion,
                )
                break

        # Enriquecer altitud y población con Open-Meteo si está disponible
        try:
            om_resultados = self._buscar_en_open_meteo(nombre_objetivo, cantidad=5, solo_peru=True)
        except (URLError, TimeoutError, json.JSONDecodeError):
            om_resultados = []

        if mejor is None and om_resultados:
            dep_norm = self._normalizar_texto(dep)
            coincidente = next(
                (u for u in om_resultados if self._normalizar_texto(u.departamento) == dep_norm),
                om_resultados[0],
            )
            return UbicacionGeografica(
                nombre=nombre_objetivo,
                latitud=coincidente.latitud,
                longitud=coincidente.longitud,
                pais="Perú",
                codigo_pais="PE",
                departamento=dep or coincidente.departamento,
                provincia=prov or coincidente.provincia,
                altitud_m=coincidente.altitud_m,
                poblacion=coincidente.poblacion,
            )

        if mejor is not None and om_resultados:
            for cand in om_resultados:
                if abs(cand.latitud - mejor.latitud) < 0.25 and abs(cand.longitud - mejor.longitud) < 0.25:
                    return UbicacionGeografica(
                        nombre=mejor.nombre,
                        latitud=mejor.latitud,
                        longitud=mejor.longitud,
                        pais="Perú",
                        codigo_pais="PE",
                        departamento=mejor.departamento,
                        provincia=mejor.provincia,
                        altitud_m=cand.altitud_m,
                        poblacion=cand.poblacion,
                    )

        return mejor

    def _combinar_y_deduplicar(
        self,
        lista_primaria: list[UbicacionGeografica],
        lista_secundaria: list[UbicacionGeografica],
        termino_busqueda: str,
    ) -> list[UbicacionGeografica]:
        termino_norm = self._normalizar_texto(termino_busqueda)
        combinadas: list[UbicacionGeografica] = []

        for candidata in lista_primaria + lista_secundaria:
            nombre_norm = self._normalizar_texto(candidata.nombre)
            duplicada_idx: int | None = None

            for idx, existente in enumerate(combinadas):
                mismo_nombre = self._normalizar_texto(existente.nombre) == nombre_norm
                cerca = (
                    abs(existente.latitud - candidata.latitud) < 0.08
                    and abs(existente.longitud - candidata.longitud) < 0.08
                )
                if mismo_nombre and cerca:
                    duplicada_idx = idx
                    break

            if duplicada_idx is None:
                combinadas.append(candidata)
            else:
                existente = combinadas[duplicada_idx]
                combinadas[duplicada_idx] = UbicacionGeografica(
                    nombre=existente.nombre,
                    latitud=existente.latitud,
                    longitud=existente.longitud,
                    pais=existente.pais or candidata.pais,
                    codigo_pais=existente.codigo_pais or candidata.codigo_pais,
                    departamento=existente.departamento or candidata.departamento,
                    provincia=existente.provincia or candidata.provincia,
                    altitud_m=(
                        existente.altitud_m
                        if existente.altitud_m is not None
                        else candidata.altitud_m
                    ),
                    poblacion=(
                        existente.poblacion
                        if existente.poblacion is not None
                        else candidata.poblacion
                    ),
                )

        def _puntaje(u: UbicacionGeografica) -> tuple[int, int, int, int]:
            nombre_u = self._normalizar_texto(u.nombre)
            es_peru = 0 if u.codigo_pais == "PE" else 1
            coincidencia = 0 if nombre_u == termino_norm else (1 if termino_norm in nombre_u else 2)
            tiene_depto = 0 if u.departamento else 1
            poblacion_inv = -(u.poblacion or 0)
            return (es_peru, coincidencia, tiene_depto, poblacion_inv)

        combinadas.sort(key=_puntaje)
        return combinadas

    def buscar_ciudades(
        self,
        consulta: str,
        limite: int = 8,
        solo_peru: bool = False,
    ) -> list[UbicacionGeografica]:
        """Busca distritos, ciudades, provincias o regiones combinando Nominatim y Open-Meteo."""
        termino = consulta.strip()
        if len(termino) < 2:
            raise ErrorGeocodificacion(
                "Ingresa al menos 2 caracteres para buscar un distrito, ciudad o región."
            )

        resultados_open_meteo: list[UbicacionGeografica] = []
        resultados_nominatim: list[UbicacionGeografica] = []
        errores: list[str] = []

        try:
            resultados_open_meteo = self._buscar_en_open_meteo(termino, limite, solo_peru)
        except (URLError, TimeoutError, json.JSONDecodeError) as exc:
            errores.append(str(exc))

        try:
            resultados_nominatim = self._buscar_en_nominatim(termino, limite=limite, solo_peru=True)
            if not solo_peru and not resultados_nominatim:
                resultados_nominatim = self._buscar_en_nominatim(
                    termino,
                    limite=limite,
                    solo_peru=False,
                )
        except (URLError, TimeoutError, json.JSONDecodeError) as exc:
            errores.append(str(exc))

        if not resultados_open_meteo and not resultados_nominatim and len(errores) >= 2:
            raise ErrorGeocodificacion(
                f"No fue posible conectar con los servicios de ubicación: {errores[0]}"
            )

        combinados = self._combinar_y_deduplicar(
            lista_primaria=resultados_nominatim,
            lista_secundaria=resultados_open_meteo,
            termino_busqueda=termino,
        )
        return combinados[:limite]

    def _obtener_regiones_peru_desde_wikipedia(self) -> list[str]:
        parametros = urlencode(
            {
                "action": "query",
                "titles": "Departamentos del Perú",
                "prop": "links",
                "plnamespace": 0,
                "pllimit": 100,
                "format": "json",
            }
        )
        url = f"{self.URL_WIKIPEDIA_API}?{parametros}"
        try:
            datos: Any = json.loads(self._solicitar_texto(url))
        except (URLError, TimeoutError, json.JSONDecodeError):
            return []

        paginas = datos.get("query", {}).get("pages", {}) if isinstance(datos, dict) else {}
        regiones: list[str] = []
        vistos: set[str] = set()

        for pagina in paginas.values():
            for enlace in pagina.get("links", []):
                titulo = str(enlace.get("title") or "")
                coincidencia = re.match(r"^Departamento de (.+)$", titulo)
                if not coincidencia:
                    continue
                nombre_region = coincidencia.group(1).strip()
                clave = self._normalizar_texto(nombre_region)
                if nombre_region and clave not in vistos:
                    vistos.add(clave)
                    regiones.append(nombre_region)

        return regiones

    def _obtener_titulares_clima_peru(self) -> str:
        try:
            xml_crudo = self._solicitar_texto(self.URL_RSS_CLIMA_PERU)
            raiz = ET.fromstring(xml_crudo)
        except (URLError, TimeoutError, ET.ParseError):
            return ""

        titulares = [
            (item.findtext("title") or "")
            for item in raiz.findall("./channel/item")[:40]
        ]
        return self._normalizar_texto(" ".join(titulares))

    def descubrir_zonas_nacionales(self, limite: int = 10) -> list[UbicacionGeografica]:
        """Descubre y geocodifica zonas peruanas activas en vivo sin listas hardcodeadas."""
        regiones_wiki = self._obtener_regiones_peru_desde_wikipedia()
        if not regiones_wiki:
            return []

        texto_noticias = self._obtener_titulares_clima_peru()
        regiones_ordenadas = sorted(
            regiones_wiki,
            key=lambda region: (
                0 if self._normalizar_texto(region) in texto_noticias else 1,
                region,
            ),
        )

        ubicaciones: list[UbicacionGeografica] = []
        claves_vistas: set[tuple[str, float, float]] = set()

        for region in regiones_ordenadas:
            if len(ubicaciones) >= limite:
                break
            try:
                resultados = self._buscar_en_open_meteo(region, cantidad=3, solo_peru=True)
            except (URLError, TimeoutError, json.JSONDecodeError):
                continue
            if not resultados:
                continue
            ubicacion = resultados[0]
            clave = (
                self._normalizar_texto(ubicacion.nombre),
                round(ubicacion.latitud, 2),
                round(ubicacion.longitud, 2),
            )
            if clave not in claves_vistas:
                claves_vistas.add(clave)
                ubicaciones.append(ubicacion)

        return ubicaciones
