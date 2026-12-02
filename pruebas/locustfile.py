"""
Prueba de carga con Locust contra el gateway HTTPS (Hito 5).

Ejemplo de uso:
  locust -f pruebas/locustfile.py --host https://localhost:8443 --headless -u 20 -r 5 -t 30s --csv resultados/carga_1x1
"""
from __future__ import annotations

import os
import random
from pathlib import Path

from locust import HttpUser, between, task

RAIZ = Path(__file__).resolve().parent.parent
API_KEY = os.getenv("API_KEY", "").strip()
IMAGENES = [
    (p.name, p.read_bytes())
    for p in sorted((RAIZ / "datos" / "imagenes").glob("*.png"))[:12]
]


class RevisorUsuario(HttpUser):
    wait_time = between(0.2, 0.8)

    def on_start(self):
        self.client.verify = False  # certificado autofirmado en local
        if not API_KEY:
            raise RuntimeError("Debe definir la variable de entorno API_KEY para ejecutar Locust.")
        self.headers = {"X-API-Key": API_KEY}

    @task(8)
    def revisar_afiche(self):
        nombre, contenido = random.choice(IMAGENES)
        self.client.post(
            "/v1/revisiones",
            files={"archivo": (nombre, contenido, "image/png")},
            headers=self.headers,
            name="POST /v1/revisiones",
        )

    @task(1)
    def consultar_salud(self):
        self.client.get("/salud", name="GET /salud")
