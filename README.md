# Observatorio Climático Nacional (ODS 13)

**Demo en vivo:** [https://observatorio-climatico-ods13.onrender.com/](https://observatorio-climatico-ods13.onrender.com/)

Aplicación web de monitoreo hidrometeorológico en tiempo real para el Perú, alineada al **Objetivo de Desarrollo Sostenible 13 (Acción por el Clima)**. Permite consultar cualquier departamento, provincia o distrito del país, evaluar anomalías térmicas y lluvias acumuladas de los últimos 10 días, proyectar riesgos a 5 días y contrastar los datos con evidencia fotográfica y reportes periodísticos reales.

## Características principales

- **Búsqueda territorial dinámica (sin listas fijas)**: Selector progresivo Departamento → Provincia → Distrito basado en el catálogo oficial de ubigeos del Perú y búsqueda libre mediante Open-Meteo Geocoding y OpenStreetMap Nominatim.
- **Monitoreo histórico y proyección a 5 días**: Consulta en vivo a Open-Meteo (`past_days=10&forecast_days=5`) con cálculo dinámico de anomalías térmicas, acumulación pluvial y alertas preventivas.
- **Evidencia real de impactos**: Recopilación de reportes recientes vía Google News RSS y fotografías documentales de eventos climáticos (inundaciones, desbordes, lluvias extremas o sequías).
- **Interfaz responsiva**: Dashboard en HTML5 + Tailwind CSS + Chart.js + Leaflet.js con modo claro/oscuro persistente y exportación directa a Excel (`.xlsx`).

## Arquitectura del proyecto

```text
├── app.py                     # Servidor REST FastAPI y puntos de entrada HTTP
├── main.py                    # Verificador CLI por ciudad
├── assets/
│   └── logo.svg               # Logotipo vectorial institucional
├── data/
│   └── .gitkeep               # Directorio de persistencia SQLite (alerta_climatica.db)
├── templates/
│   └── index.html             # Frontend responsivo (Tailwind CSS + Chart.js + Leaflet)
└── src/
    ├── models.py              # Entidades de dominio con validación
    ├── strategies.py          # Patrón Strategy para clasificación de alertas térmicas y pluviales
    ├── repository.py          # Patrón Repository sobre SQLite con historial relacional
    ├── geocoding_extractor.py # Resolución territorial y escaneo nacional dinámico
    ├── weather_extractor.py   # Series diarias (10 días observados + 5 días proyectados)
    ├── analyzer.py            # Diagnóstico situacional y proyección a 5 días
    └── evidence_extractor.py  # Noticias RSS y archivo fotográfico de impactos climáticos
```

## Ejecución local

1. Crea un entorno virtual e instala las dependencias:
   ```bash
   python -m venv .venv
   .venv\Scripts\activate      # En Linux/macOS: source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. Inicia el servidor de desarrollo con Uvicorn:
   ```bash
   uvicorn app:app --reload
   ```

3. Abre en tu navegador: `http://127.0.0.1:8000`

## Despliegue en producción (Render / Linux)

Comando de inicio recomendado:
```bash
uvicorn app:app --host 0.0.0.0 --port $PORT
```
El directorio `data/` y las tablas SQLite se crean automáticamente al iniciar la aplicación.
