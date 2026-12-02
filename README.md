# Revisor ortográfico de piezas gráficas (EP3)

Sistema de revisión ortográfica para afiches y banners (`APROBAR`, `CORREGIR`, `REVISION_MANUAL`) compuesto por cuatro servicios en Docker Compose: **modelo** (Tesseract 5 + corrector estadístico), **api** (FastAPI con autenticación, rate limiting y métricas), **gateway** (Nginx con TLS y balanceo) y **dashboard** (Streamlit).

## Levantar el sistema en 3 pasos

1. **Configurar variables de entorno (sin subir claves al repositorio):**
   ```powershell
   Copy-Item .env.example .env
   ```
   Edita `.env` y define tu propia clave en `API_KEY` (`.env` está excluido en `.gitignore`).

2. **Construir y levantar los contenedores:**
   ```powershell
   docker compose up -d --build
   ```

3. **Acceder a los servicios:**
   - **Dashboard (Streamlit):** `http://localhost:8501`
   - **API por HTTPS (Gateway Nginx):** `https://localhost:8443/salud`
   - **Swagger / OpenAPI:** `https://localhost:8443/docs`

> El puerto HTTP directo de la API (`8000`) y del modelo (`8080`) permanecen cerrados al exterior; el tráfico externo entra solo por HTTPS (`8443`).

## Verificación, pruebas y carga

- **Verificar contrato de la API:**
  ```powershell
  python verificar_contrato.py --url https://localhost:8443 --clave TU_CLAVE --limite 60
  ```
- **Ejecutar pruebas unitarias y de integración (`pytest`):**
  ```powershell
  pytest pruebas -v
  ```
- **Escalar réplicas y medir carga con Locust:**
  ```powershell
  $env:LIMITE_POR_MINUTO="10000"
  docker compose up -d --scale modelo=2 --scale api=2
  locust -f pruebas/locustfile.py --host https://localhost:8443 --headless -u 15 -r 5 -t 30s --csv resultados/carga_2x2
  ```
- **Evaluar calidad del modelo:**
  ```powershell
  python entrenamiento/evaluar.py --datos datos --modelo modelo --salida resultados/evaluacion.json
  ```

## Créditos y licencias

- Vocabulario base de frecuencias derivado de [`wordfreq`](https://github.com/rspeer/wordfreq) (licencia CC BY-SA 4.0).
- Fuentes tipográficas DejaVu incluidas en `entrenamiento/fuentes/` bajo su licencia correspondiente.
