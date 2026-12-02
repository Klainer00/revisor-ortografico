"""Pruebas de integracion y contrato de la API REST (Hito 6)."""
from __future__ import annotations

import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app.api import BackendLocal, MAX_BYTES, crear_app

CLAVE = "clave-pruebas-integracion"
HEADERS = {"X-API-Key": CLAVE}
FUENTE_RUTA = Path(__file__).resolve().parent.parent / "entrenamiento" / "fuentes" / "DejaVuSans-Bold.ttf"


@pytest.fixture(scope="module")
def cliente():
    return TestClient(crear_app(BackendLocal(), CLAVE, limite_por_minuto=1000))


def _crear_png_con_texto(texto: str, borrosa: bool = False) -> bytes:
    img = Image.new("RGB", (900, 220), "#FFFFFF")
    draw = ImageDraw.Draw(img)
    fuente = ImageFont.truetype(str(FUENTE_RUTA), 42)
    draw.text((40, 80), texto, font=fuente, fill="#111111")
    if borrosa:
        img = img.filter(ImageFilter.GaussianBlur(12))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_salud_sin_clave_200(cliente):
    r = cliente.get("/salud")
    assert r.status_code == 200 and r.json()["estado"] == "ok"


def test_swagger_publicado_200(cliente):
    assert cliente.get("/openapi.json").status_code == 200
    assert cliente.get("/docs").status_code == 200


def test_sin_clave_401(cliente, img_limpia):
    r = cliente.post("/v1/revisiones", files={"archivo": ("a.png", img_limpia.read_bytes(), "image/png")})
    assert r.status_code == 401


def test_clave_incorrecta_401(cliente, img_limpia):
    r = cliente.post(
        "/v1/revisiones",
        headers={"X-API-Key": "incorrecta"},
        files={"archivo": ("a.png", img_limpia.read_bytes(), "image/png")},
    )
    assert r.status_code == 401


def test_tipo_no_soportado_415(cliente):
    r = cliente.post("/v1/revisiones", headers=HEADERS, files={"archivo": ("notas.txt", b"hola", "text/plain")})
    assert r.status_code == 415


def test_archivo_corrupto_400(cliente):
    r = cliente.post("/v1/revisiones", headers=HEADERS, files={"archivo": ("mala.png", b"no-es-imagen", "image/png")})
    assert r.status_code == 400


def test_sin_archivo_422(cliente):
    r = cliente.post("/v1/revisiones", headers=HEADERS)
    assert r.status_code == 422


def test_imagen_supera_5mb_413(cliente):
    grande = b"\x89PNG" + b"0" * (MAX_BYTES + 1024)
    r = cliente.post("/v1/revisiones", headers=HEADERS, files={"archivo": ("grande.png", grande, "image/png")})
    assert r.status_code == 413


def test_imagen_limpia_aprobar_200(cliente, img_limpia):
    r = cliente.post("/v1/revisiones", headers=HEADERS, files={"archivo": (img_limpia.name, img_limpia.read_bytes(), "image/png")})
    assert r.status_code == 200
    j = r.json()
    assert j["decision"] == "APROBAR"
    assert j["faltas"] == []
    assert "id" in j and "latencia_ms" in j


def test_imagen_con_falta_corregir_200(cliente, img_con_falta):
    ruta, _ = img_con_falta
    r = cliente.post("/v1/revisiones", headers=HEADERS, files={"archivo": (ruta.name, ruta.read_bytes(), "image/png")})
    assert r.status_code == 200
    j = r.json()
    assert j["decision"] == "CORREGIR"
    assert len(j["faltas"]) >= 1
    falta = j["faltas"][0]
    assert {"palabra", "sugerencias", "motivo", "caja"} <= set(falta)


def test_imagen_tilde_omitida_via_api(cliente):
    datos = _crear_png_con_texto("Matricula abierta para estudiantes")
    r = cliente.post("/v1/revisiones", headers=HEADERS, files={"archivo": ("tilde.png", datos, "image/png")})
    assert r.status_code == 200
    j = r.json()
    assert j["decision"] == "CORREGIR"
    assert any(f["tipo"] == "tilde" and "Matrícula" in f["sugerencias"] for f in j["faltas"])


def test_imagen_muy_borrosa_revision_manual(cliente):
    datos = _crear_png_con_texto("Texto ilegible", borrosa=True)
    r = cliente.post("/v1/revisiones", headers=HEADERS, files={"archivo": ("borrosa.png", datos, "image/png")})
    assert r.status_code == 200
    assert r.json()["decision"] == "REVISION_MANUAL"


def test_imagen_jpeg_valida_200(cliente, img_limpia):
    buf = io.BytesIO()
    with Image.open(img_limpia) as im:
        im.convert("RGB").save(buf, format="JPEG")
    r = cliente.post("/v1/revisiones", headers=HEADERS, files={"archivo": ("afiche.jpg", buf.getvalue(), "image/jpeg")})
    assert r.status_code == 200
    assert r.json()["decision"] == "APROBAR"


def test_historial_y_metricas_con_percentiles(cliente):
    hist = cliente.get("/v1/revisiones", headers=HEADERS)
    assert hist.status_code == 200 and isinstance(hist.json(), list) and len(hist.json()) >= 1
    met = cliente.get("/v1/metricas", headers=HEADERS)
    assert met.status_code == 200
    lat = met.json()["latencia_ms"]
    assert lat["p99"] >= lat["p95"] >= lat["p50"] >= 0


def test_rate_limit_429(img_limpia):
    c = TestClient(crear_app(BackendLocal(), CLAVE, limite_por_minuto=3))
    codigos = [c.get("/v1/revisiones", headers=HEADERS).status_code for _ in range(5)]
    assert codigos == [200, 200, 200, 429, 429]


def test_modelo_no_responde_502(img_limpia):
    class BackendRoto:
        nombre = "http"

        def revisar(self, contenido, content_type):
            raise ConnectionError("modelo caido")

    c = TestClient(crear_app(BackendRoto(), CLAVE, limite_por_minuto=100))
    r = c.post("/v1/revisiones", headers=HEADERS, files={"archivo": (img_limpia.name, img_limpia.read_bytes(), "image/png")})
    assert r.status_code == 502
