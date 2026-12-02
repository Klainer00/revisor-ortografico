"""
Dashboard web en Streamlit para el revisor ortografico de afiches (Hito 4).
Consume exclusivamente la API REST (nunca llama al modelo directamente).

Variables de entorno:
  API_URL     URL base de la API (defecto: http://api:8000 en Docker Compose).
  API_KEY     Clave de acceso enviada en X-API-Key.
  VERIFY_TLS  'true' o 'false' (defecto: false para certificado autofirmado).
"""
from __future__ import annotations

import io
import os

import pandas as pd
import requests
import streamlit as st
from PIL import Image, ImageDraw, ImageFont, ImageOps

API_URL = os.getenv("API_URL", "http://api:8000").rstrip("/")
API_KEY_ENV = os.getenv("API_KEY", "").strip()
VERIFY_TLS = os.getenv("VERIFY_TLS", "false").strip().lower() == "true"

SEMAFORO = {
    "APROBAR": ("success", "🟢 APROBAR — Pieza lista para publicar"),
    "CORREGIR": ("error", "🔴 CORREGIR — Corregir faltas antes de publicar"),
    "REVISION_MANUAL": ("warning", "🟡 REVISIÓN MANUAL — Verificar manualmente antes de publicar"),
}


def dibujar_cajas(imagen_bytes: bytes, faltas: list[dict], dudosas: list[dict]) -> Image.Image:
    """Dibuja rectangulos y etiquetas sobre cada palabra marcada en faltas o dudosas."""
    with Image.open(io.BytesIO(imagen_bytes)) as raw:
        img = ImageOps.exif_transpose(raw).convert("RGB")
    draw = ImageDraw.Draw(img)
    fuente = ImageFont.load_default()
    grosor = max(2, round(min(img.width, img.height) / 220))

    marcadas = [(f, "#DC2626", True) for f in faltas] + [(d, "#D97706", False) for d in dudosas]
    for item, color, es_falta in marcadas:
        caja = item.get("caja") or {}
        x = int(caja.get("x", 0))
        y = int(caja.get("y", 0))
        w = int(caja.get("ancho", 0))
        h = int(caja.get("alto", 0))
        if w <= 0 or h <= 0:
            continue
        draw.rectangle([x, y, x + w, y + h], outline=color, width=grosor)
        sugs = item.get("sugerencias") or []
        etiqueta = f"{item.get('palabra', '')} -> {sugs[0]}" if (es_falta and sugs) else (
            item.get("palabra", "") if es_falta else f"{item.get('palabra', '')} (?)"
        )
        tb = draw.textbbox((0, 0), etiqueta, font=fuente)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        ty = max(0, y - th - 6)
        draw.rectangle([x, ty, x + tw + 8, ty + th + 4], fill=color)
        draw.text((x + 4, ty + 2), etiqueta, fill="#FFFFFF", font=fuente)
    return img


def construir_tabla(faltas: list[dict], dudosas: list[dict]) -> pd.DataFrame:
    """Arma la tabla explicativa con palabra, tipo, sugerencias, confianza OCR y motivo."""
    filas = []
    for f in faltas:
        sugs = ", ".join(f.get("sugerencias") or []) or "Sin sugerencias"
        filas.append({
            "Estado": "Falta",
            "Palabra": f.get("palabra", ""),
            "Tipo": f.get("tipo", ""),
            "Sugerencias": sugs,
            "Confianza OCR": f.get("confianza_ocr", ""),
            "Motivo": f.get("motivo", ""),
        })
    for d in dudosas:
        filas.append({
            "Estado": "Dudosa",
            "Palabra": d.get("palabra", ""),
            "Tipo": "baja_confianza",
            "Sugerencias": "Revisar en imagen",
            "Confianza OCR": d.get("confianza_ocr", ""),
            "Motivo": d.get("motivo", ""),
        })
    return pd.DataFrame(filas)


def main():
    st.set_page_config(page_title="Revisor Ortográfico de Afiches", layout="wide")
    st.title("Revisor ortográfico de piezas gráficas")
    st.caption("Sube un afiche o banner (PNG/JPEG) para validar su ortografía antes de publicar.")

    with st.sidebar:
        st.header("Conexión a la API")
        st.text(f"Endpoint: {API_URL}")
        api_key = API_KEY_ENV or st.text_input("X-API-Key", type="password")

    archivo = st.file_uploader("Sube una imagen PNG o JPEG (máximo 5 MB)", type=["png", "jpg", "jpeg"])

    if archivo is not None and st.button("Revisar pieza gráfica", type="primary"):
        if not api_key:
            st.error("Falta configurar API_KEY.")
            st.stop()
        datos = archivo.getvalue()
        tipo = archivo.type or ("image/png" if archivo.name.lower().endswith(".png") else "image/jpeg")
        try:
            resp = requests.post(
                f"{API_URL}/v1/revisiones",
                files={"archivo": (archivo.name, datos, tipo)},
                headers={"X-API-Key": api_key},
                timeout=60,
                verify=VERIFY_TLS,
            )
        except requests.RequestException as exc:
            st.error(f"No se pudo conectar con la API: {exc}")
            st.stop()

        if resp.status_code != 200:
            detalle = resp.text
            try:
                detalle = resp.json().get("detail", detalle)
            except ValueError:
                pass
            st.error(f"Error {resp.status_code} de la API: {detalle}")
            st.stop()

        res = resp.json()
        st.session_state["ultimo_resultado"] = res
        st.session_state["ultima_imagen"] = datos

    if "ultimo_resultado" in st.session_state:
        res = st.session_state["ultimo_resultado"]
        datos_img = st.session_state["ultima_imagen"]
        decision = res.get("decision", "REVISION_MANUAL")
        nivel, titulo = SEMAFORO.get(decision, ("info", decision))
        getattr(st, nivel)(titulo)
        st.write(f"**Motivo de la decisión:** {res.get('motivo_decision', '')}")

        resumen = res.get("resumen", {})
        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("Palabras leídas", resumen.get("palabras_leidas", 0))
        c2.metric("Palabras revisadas", resumen.get("palabras_revisadas", 0))
        c3.metric("Faltas", resumen.get("faltas", 0))
        c4.metric("Dudosas", resumen.get("dudosas", 0))
        c5.metric("Latencia API (ms)", res.get("latencia_ms", 0))

        faltas = res.get("faltas", [])
        dudosas = res.get("dudosas", [])

        col_img, col_tab = st.columns([1.1, 1.0])
        with col_img:
            st.subheader("Imagen analizada")
            img_anotada = dibujar_cajas(datos_img, faltas, dudosas)
            st.image(img_anotada, use_container_width=True)
        with col_tab:
            st.subheader("Palabras marcadas y explicación")
            df = construir_tabla(faltas, dudosas)
            if df.empty:
                st.info("No se encontraron faltas ni palabras dudosas en la pieza.")
            else:
                st.dataframe(df, use_container_width=True, hide_index=True)

        with st.expander("Texto detectado por OCR y detalle JSON"):
            st.write(res.get("texto_detectado", ""))
            st.json(res)

    st.divider()
    col_h, col_m = st.columns([1.3, 1.0])
    with col_h:
        st.subheader("Historial reciente")
        if api_key:
            try:
                hist = requests.get(
                    f"{API_URL}/v1/revisiones",
                    headers={"X-API-Key": api_key},
                    timeout=5,
                    verify=VERIFY_TLS,
                )
                if hist.status_code == 200 and hist.json():
                    st.dataframe(pd.DataFrame(hist.json()), use_container_width=True, hide_index=True)
                else:
                    st.info("Aún no hay revisiones registradas.")
            except requests.RequestException:
                st.info("Historial no disponible.")
    with col_m:
        st.subheader("Métricas de la API")
        if api_key:
            try:
                met = requests.get(
                    f"{API_URL}/v1/metricas",
                    headers={"X-API-Key": api_key},
                    timeout=5,
                    verify=VERIFY_TLS,
                )
                if met.status_code == 200:
                    m = met.json()
                    lat = m.get("latencia_ms", {})
                    m1, m2, m3 = st.columns(3)
                    m1.metric("OK", m.get("solicitudes_ok", 0))
                    m2.metric("4xx / 5xx", f"{m.get('errores_4xx', 0)} / {m.get('errores_5xx', 0)}")
                    m3.metric("p50 / p95 ms", f"{lat.get('p50', 0)} / {lat.get('p95', 0)}")
            except requests.RequestException:
                st.info("Métricas no disponibles.")


if __name__ == "__main__":
    main()
