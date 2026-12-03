#!/usr/bin/env python3
"""Servidor local de solo interfaces para Matick (C:\\IA\\Matick).

No carga modelos GGUF, no importa PyTorch ni ejecuta inferencia todavía.
Sirve únicamente la interfaz web y expone el estado pasivo de solo interfaz.
"""

from __future__ import annotations

import argparse
import functools
import json
import os
import subprocess
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
WEB_DIR = ROOT_DIR / "web"


class MatickInterfazHandler(SimpleHTTPRequestHandler):
    def _enviar_json(self, codigo: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def end_headers(self) -> None:
        # CSP estricta compatible con cero <style> en línea
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; script-src 'self'; connect-src 'self'",
        )
        super().end_headers()

    def do_GET(self) -> None:
        ruta = self.path.split("?", 1)[0]
        if ruta == "/api/estado":
            self._enviar_json(
                200,
                {
                    "programa": "Matick",
                    "modo": "solo_interfaz",
                    "motor_conectado": False,
                    "modelo_asignado": "Tal",
                    "carpeta": str(ROOT_DIR),
                },
            )
            return
        if ruta == "/":
            self.path = "/index.html"
        super().do_GET()

    def do_POST(self) -> None:
        ruta = self.path.split("?", 1)[0]
        if ruta == "/api/abrir-carpeta":
            try:
                if os.name == "nt":
                    subprocess.Popen(["explorer", str(ROOT_DIR)])
                self._enviar_json(200, {"ok": True, "mensaje": f"Abriendo carpeta: {ROOT_DIR}"})
            except OSError as exc:
                self._enviar_json(500, {"ok": False, "mensaje": str(exc)})
            return
        self._enviar_json(404, {"ok": False, "mensaje": "Ruta no disponible en modo solo interfaz."})

    def log_message(self, format: str, *args) -> None:
        return


def main() -> None:
    parser = argparse.ArgumentParser(description="Servidor local de interfaces de Matick.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8795)
    args = parser.parse_args()

    handler = functools.partial(MatickInterfazHandler, directory=str(WEB_DIR))
    httpd = ThreadingHTTPServer((args.host, args.port), handler)
    print(f"Matick (solo interfaz) escuchando en http://{args.host}:{args.port}/", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
