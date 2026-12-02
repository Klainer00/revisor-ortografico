"""
API REST del revisor ortografico de piezas graficas (Hito 2).

Configuracion por variables de entorno:
  API_KEY            Clave requerida en el encabezado X-API-Key (obligatoria).
  LIMITE_POR_MINUTO  Maximo de solicitudes por minuto por clave (defecto: 60).
  BACKEND            'http' (defecto, llama al contenedor modelo) o 'local'.
  MODELO_URL         URL base del servicio modelo (defecto: http://modelo:8080).
"""
from __future__ import annotations

import io
import os
import secrets
import time
import uuid
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone

import requests
from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.security import APIKeyHeader
from PIL import Image, UnidentifiedImageError

MAX_BYTES = 5 * 1024 * 1024  # 5 MB
TIPOS_SOPORTADOS = {"image/png", "image/jpeg"}
FORMATOS_IMAGEN = {"PNG", "JPEG"}

esquema_clave = APIKeyHeader(name="X-API-Key", auto_error=False)


class BackendLocal:
    """Ejecuta el modelo directamente en memoria (util para pruebas sin contenedor modelo)."""

    nombre = "local"

    def __init__(self):
        from app.modelo import RevisorOrtografico

        self.modelo = RevisorOrtografico.cargar()

    def revisar(self, contenido: bytes, content_type: str) -> dict:
        with Image.open(io.BytesIO(contenido)) as img:
            img.load()
            return self.modelo.revisar(img.copy())


class BackendHttp:
    """Envia la imagen al servidor del modelo por HTTP (/invocations)."""

    nombre = "http"

    def __init__(self, url: str, timeout: int = 30):
        self.url = url.rstrip("/")
        self.timeout = timeout

    def revisar(self, contenido: bytes, content_type: str) -> dict:
        r = requests.post(
            f"{self.url}/invocations",
            data=contenido,
            headers={"Content-Type": content_type},
            timeout=self.timeout,
        )
        r.raise_for_status()
        return r.json()


def calcular_percentil(valores: list[float], p: int) -> float:
    """Calcula el percentil p (0-100) sobre una lista de latencias en milisegundos."""
    if not valores:
        return 0.0
    ordenados = sorted(valores)
    indice = min(len(ordenados) - 1, int(round(p / 100 * (len(ordenados) - 1))))
    return round(ordenados[indice], 1)


def _validar_imagen(contenido: bytes) -> None:
    """Verifica que los bytes correspondan a una imagen PNG o JPEG integra."""
    if not contenido:
        raise HTTPException(status_code=400, detail="El archivo esta vacio.")
    try:
        with Image.open(io.BytesIO(contenido)) as img:
            formato = img.format
            img.load()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise HTTPException(status_code=400, detail="El archivo no es una imagen PNG o JPEG valida.") from exc
    if formato not in FORMATOS_IMAGEN:
        raise HTTPException(
            status_code=400,
            detail=f"Formato de imagen no valido ({formato}). Use PNG o JPEG.",
        )


def crear_app(backend, api_key: str, limite_por_minuto: int = 60) -> FastAPI:
    """Construye la aplicacion FastAPI con seguridad, rate limiting, historial y metricas."""
    if not api_key:
        raise ValueError("API_KEY no puede estar vacia.")

    app = FastAPI(
        title="API Revisor Ortografico",
        version="1.0.0",
        description="Valida piezas graficas (PNG/JPEG), consulta el modelo OCR+corrector y expone historial y metricas.",
    )

    estado = {
        "ok": 0,
        "e4": 0,
        "e5": 0,
        "decisiones": Counter(),
        "latencias": deque(maxlen=2000),
        "historial": deque(maxlen=200),
        "ventanas": defaultdict(deque),
    }

    @app.exception_handler(RequestValidationError)
    async def manejar_validacion(request: Request, exc: RequestValidationError):
        estado["e4"] += 1
        return await request_validation_exception_handler(request, exc)

    async def autenticar(clave: str | None = Depends(esquema_clave)) -> None:
        recibida = clave or ""
        if not secrets.compare_digest(recibida.encode("utf-8"), api_key.encode("utf-8")):
            estado["e4"] += 1
            raise HTTPException(status_code=401, detail="Falta la clave X-API-Key o es incorrecta.")

        ventana = estado["ventanas"][recibida]
        ahora = time.time()
        while ventana and ahora - ventana[0] > 60:
            ventana.popleft()
        if len(ventana) >= limite_por_minuto:
            estado["e4"] += 1
            raise HTTPException(
                status_code=429,
                detail="Demasiadas solicitudes por minuto.",
                headers={"Retry-After": "60"},
            )
        ventana.append(ahora)

    @app.get("/salud", tags=["operacion"], summary="Estado del servicio API")
    def salud():
        return {"estado": "ok", "backend": backend.nombre}

    @app.post(
        "/v1/revisiones",
        tags=["revisiones"],
        summary="Revisar ortografia de una pieza grafica",
        dependencies=[Depends(autenticar)],
    )
    async def crear_revision(archivo: UploadFile = File(..., description="Imagen PNG o JPEG (maximo 5 MB)")):
        tipo = (archivo.content_type or "").split(";")[0].strip().lower()
        if tipo not in TIPOS_SOPORTADOS:
            estado["e4"] += 1
            raise HTTPException(
                status_code=415,
                detail=f"Tipo de archivo no soportado: {tipo or 'desconocido'}. Use image/png o image/jpeg.",
            )

        contenido = await archivo.read(MAX_BYTES + 1)
        if len(contenido) > MAX_BYTES:
            estado["e4"] += 1
            raise HTTPException(status_code=413, detail="La imagen supera el limite de 5 MB.")

        try:
            _validar_imagen(contenido)
        except HTTPException:
            estado["e4"] += 1
            raise

        t0 = time.perf_counter()
        try:
            resultado = await run_in_threadpool(backend.revisar, contenido, tipo)
        except Exception as exc:  # noqa: BLE001
            estado["e5"] += 1
            raise HTTPException(status_code=502, detail=f"El modelo no respondio: {type(exc).__name__}") from exc

        latencia_ms = round((time.perf_counter() - t0) * 1000, 1)
        estado["latencias"].append(latencia_ms)
        estado["ok"] += 1
        decision = resultado.get("decision")
        if decision:
            estado["decisiones"][decision] += 1

        respuesta = {
            "id": uuid.uuid4().hex[:12],
            "fecha": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "archivo": archivo.filename or "imagen",
            "latencia_ms": latencia_ms,
            **resultado,
        }
        estado["historial"].appendleft(
            {
                "id": respuesta["id"],
                "fecha": respuesta["fecha"],
                "archivo": respuesta["archivo"],
                "decision": decision,
                "motivo_decision": resultado.get("motivo_decision"),
                "resumen": resultado.get("resumen"),
                "latencia_ms": latencia_ms,
            }
        )
        return respuesta

    @app.get(
        "/v1/revisiones",
        tags=["revisiones"],
        summary="Historial reciente de revisiones",
        dependencies=[Depends(autenticar)],
    )
    def listar_revisiones(limite: int = 20):
        tope = max(1, min(limite, 200))
        return list(estado["historial"])[:tope]

    @app.get(
        "/v1/metricas",
        tags=["operacion"],
        summary="Metricas de solicitudes y latencias",
        dependencies=[Depends(autenticar)],
    )
    def obtener_metricas():
        latencias = list(estado["latencias"])
        total = estado["ok"] + estado["e4"] + estado["e5"]
        return {
            "solicitudes_ok": estado["ok"],
            "errores_4xx": estado["e4"],
            "errores_5xx": estado["e5"],
            "tasa_error": round((estado["e4"] + estado["e5"]) / total, 4) if total else 0.0,
            "decisiones": dict(estado["decisiones"]),
            "latencia_ms": {
                "p50": calcular_percentil(latencias, 50),
                "p95": calcular_percentil(latencias, 95),
                "p99": calcular_percentil(latencias, 99),
            },
        }

    return app


def crear_app_desde_entorno() -> FastAPI:
    """Factory usada por uvicorn para leer la configuracion desde variables de entorno."""
    api_key = os.environ.get("API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Debe definir la variable de entorno API_KEY.")
    modo = os.getenv("BACKEND", "http").strip().lower()
    if modo == "local":
        backend = BackendLocal()
    else:
        modelo_url = os.getenv("MODELO_URL", "http://modelo:8080")
        backend = BackendHttp(modelo_url)
    limite = int(os.getenv("LIMITE_POR_MINUTO", "60"))
    return crear_app(backend, api_key, limite_por_minuto=limite)
