#!/usr/bin/env python3
r"""Sandbox en español mexicano para Tal dentro de C:\IA\Matick.

Otorga a Tal permisos en toda la computadora mediante 5 herramientas claras y auditables:
  - Leer()      -> Lee texto, código, PDFs, DOCX, XLSX, PPTX, metadatos de fotos y videos.
  - Buscar()    -> Busca súper rápido con EmbeddingGemma 2 (fotos, videos, contexto, PDFs, audio, código) + disco.
  - Crear()     -> Crea archivos o carpetas en la PC (respaldo automático si sobrescribe).
  - Editar()    -> Edita archivos existentes guardando respaldo automático reversible en la bóveda.
  - Ejecutar()  -> Ejecuta comandos PowerShell/programas con tiempo límite y barrera contra comandos destructivos.

Todo vive en `C:\IA\Matick\datos\sandbox\` (`politica.json`, `bitacora.jsonl`, `respaldos\`).
"""
from __future__ import annotations

import argparse
import ast
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

ROOT_MATICK = Path(__file__).resolve().parents[1]
if str(ROOT_MATICK) not in sys.path:
    sys.path.insert(0, str(ROOT_MATICK))

from motor.buscador_embedding import (
    IndiceSemanticoPC,
    clasificar_tipo_archivo,
    es_ruta_excluida,
    extraer_foto,
    extraer_office_o_texto,
    extraer_pdf,
    extraer_video,
)

DATA_DIR = Path(os.environ.get("MATICK_DATA_DIR", str(ROOT_MATICK / "datos"))).resolve()
SANDBOX_DIR = DATA_DIR / "sandbox"
POLITICA_PATH = SANDBOX_DIR / "politica.json"
BITACORA_PATH = SANDBOX_DIR / "bitacora.jsonl"
RESPALDOS_DIR = SANDBOX_DIR / "respaldos"

POLITICA_DEFAULT: dict[str, Any] = {
    "nombre": "Sandbox de Tal (Español Mexicano)",
    "modo": "pc_completa_protegida",  # pc_completa_protegida | solo_workspace | solo_lectura
    "alcance": "Toda la computadora (C:, D:, E:, F:)",
    "permisos": {
        "Leer": True,
        "Buscar": True,
        "Crear": True,
        "Editar": True,
        "Ejecutar": True,
    },
    "respaldo_automatico_al_editar": True,
    "proteger_sistema_windows": True,
    "proteger_privacidad_y_secretos": True,
    "tiempo_max_ejecutar_s": 30,
    "rutas_protegidas_escritura": [
        r"C:\Windows",
        r"C:\Program Files",
        r"C:\Program Files (x86)",
        r"C:\ProgramData\Microsoft",
    ],
    "carpetas_rapidas_pc": [
        str(ROOT_MATICK),
        str(Path.home() / "Desktop"),
        str(Path.home() / "Documents"),
        str(Path.home() / "Pictures"),
        str(Path.home() / "Videos"),
        str(Path.home() / "Downloads"),
    ],
}

_PATRONES_ROJOS_COMANDO = [
    (r"\bformat(?:\.com)?\s+[a-z]:", "Formateo de unidad de disco"),
    (r"\bdiskpart\b", "Modificación directa de particiones (diskpart)"),
    (r"\bclear-disk\b|\bremove-partition\b|\binitialize-disk\b", "Borrado o reinicialización de disco/partición"),
    (r"\bbcdedit\b|\bbootrec\b", "Alteración del arranque de Windows"),
    (r"\breg\s+delete\s+hk(?:lm|cr)\b", "Eliminación en el Registro crítico de Windows"),
    (r"\b(?:shutdown|stop-computer|restart-computer)\b", "Apagado o reinicio forzado del equipo"),
    (r"\b(?:remove-item|rm|del|rd|rmdir)\b.{0,80}(?:c:\\windows|c:\\program files|c:\\\s*$|c:\\\*\s*$)", "Borrado destructivo en carpetas críticas del sistema"),
    (r"\bcipher\s+/w:", "Sobrescritura de espacio libre en disco"),
    (r"\bvssadmin\s+delete\s+shadows\b", "Eliminación de puntos de restauración de Windows"),
]


def _ahora_iso() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _ruta_bajo(ruta: Path, prefijo: str) -> bool:
    try:
        r = str(ruta.resolve()).lower()
        p = str(Path(prefijo).resolve()).lower().rstrip("\\")
        return r == p or r.startswith(p + "\\")
    except Exception:
        return False


def _es_privada_o_secreto(ruta: Path) -> bool:
    nombre = ruta.name.lower()
    ruta_s = str(ruta).lower()
    if ruta.suffix.lower() in {".pem", ".key", ".pfx", ".p12", ".kdbx", ".jks"}:
        return True
    if nombre in {".env", ".env.local", ".env.production", "id_rsa", "id_ed25519", "credentials.json"}:
        return True
    for pat in ("datos_salud", "health_connect", "salud_privada", "biometria"):
        if pat in ruta_s:
            return True
    return False


class SandboxTal:
    """Sandbox en español mexicano con permisos Leer(), Buscar(), Crear(), Editar() y Ejecutar()."""

    def __init__(
        self,
        sandbox_dir: Path = SANDBOX_DIR,
        buscador: IndiceSemanticoPC | None = None,
    ) -> None:
        self.sandbox_dir = Path(sandbox_dir)
        self.sandbox_dir.mkdir(parents=True, exist_ok=True)
        self.politica_path = self.sandbox_dir / "politica.json"
        self.bitacora_path = self.sandbox_dir / "bitacora.jsonl"
        self.respaldos_dir = self.sandbox_dir / "respaldos"
        self.respaldos_dir.mkdir(parents=True, exist_ok=True)
        self.politica = self._cargar_o_crear_politica()
        self._buscador = buscador

    @property
    def buscador(self) -> IndiceSemanticoPC:
        if self._buscador is None:
            self._buscador = IndiceSemanticoPC()
        return self._buscador

    def _cargar_o_crear_politica(self) -> dict[str, Any]:
        if self.politica_path.is_file():
            try:
                data = json.loads(self.politica_path.read_text(encoding="utf-8"))
                merged = dict(POLITICA_DEFAULT)
                merged.update(data)
                return merged
            except Exception:
                pass
        self.politica_path.write_text(json.dumps(POLITICA_DEFAULT, indent=2, ensure_ascii=False), encoding="utf-8")
        return dict(POLITICA_DEFAULT)

    def actualizar_politica(self, cambios: dict[str, Any]) -> dict[str, Any]:
        self.politica.update(cambios)
        self.politica_path.write_text(json.dumps(self.politica, indent=2, ensure_ascii=False), encoding="utf-8")
        self._registrar("Politica", "amarillo", "politica.json", True, "Política del Sandbox actualizada.")
        return {"ok": True, "politica": self.politica}

    def _registrar(self, herramienta: str, nivel: str, objetivo: str, ok: bool, resumen: str, respaldo_id: str = "") -> None:
        entrada = {
            "fecha": _ahora_iso(),
            "herramienta": herramienta,
            "nivel": nivel,
            "objetivo": objetivo[:300],
            "ok": ok,
            "resumen": resumen[:300],
            "respaldo_id": respaldo_id,
        }
        try:
            with self.bitacora_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(entrada, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _validar_alcance(self, ruta: Path, escritura: bool) -> str | None:
        modo = str(self.politica.get("modo", "pc_completa_protegida"))
        if escritura and modo == "solo_lectura":
            return "El Sandbox está en modo solo lectura; no se permiten cambios ahorita."
        if modo == "solo_workspace" and not _ruta_bajo(ruta, str(ROOT_MATICK)):
            return f"El Sandbox está limitado a {ROOT_MATICK}. Cambia el modo a 'pc_completa_protegida' para operar en toda la PC."
        if self.politica.get("proteger_privacidad_y_secretos", True) and _es_privada_o_secreto(ruta):
            return "Bloqueado por privacidad del Sandbox: no se leen ni exponen llaves, secretos (.env/.key) ni datos privados de salud."
        if escritura and self.politica.get("proteger_sistema_windows", True):
            for prot in self.politica.get("rutas_protegidas_escritura", []):
                if _ruta_bajo(ruta, prot):
                    return f"Bloqueado por protección de Windows: no se modifica '{prot}' sin permiso explícito."
        return None

    def _crear_respaldo(self, ruta: Path) -> dict[str, str]:
        rid = f"{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        carpeta = self.respaldos_dir / rid
        carpeta.mkdir(parents=True, exist_ok=True)
        copia = carpeta / ruta.name
        shutil.copy2(ruta, copia)
        meta = {"id": rid, "fecha": _ahora_iso(), "origen": str(ruta.resolve()), "copia": str(copia)}
        (carpeta / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        return meta

    # ------------------------------------------------------------------
    # 1. Leer()
    # ------------------------------------------------------------------
    def Leer(
        self,
        ruta: str | Path,
        linea_inicio: int = 1,
        max_lineas: int = 180,
        bytes_max: int = 65536,
    ) -> dict[str, Any]:
        if not self.politica.get("permisos", {}).get("Leer", True):
            return {"ok": False, "herramienta": "Leer()", "error": "El permiso Leer() está desactivado en el Sandbox."}

        p = Path(os.path.expandvars(os.path.expanduser(str(ruta).strip().strip('"\''))))
        bloqueo = self._validar_alcance(p, escritura=False)
        if bloqueo:
            self._registrar("Leer()", "rojo", str(p), False, bloqueo)
            return {"ok": False, "herramienta": "Leer()", "nivel": "rojo", "error": bloqueo}

        if not p.exists():
            msg = f"No encontré la ruta: {p}"
            self._registrar("Leer()", "verde", str(p), False, msg)
            return {"ok": False, "herramienta": "Leer()", "error": msg}

        if p.is_dir():
            elementos = []
            try:
                for item in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:120]:
                    if es_ruta_excluida(item):
                        continue
                    elementos.append({
                        "nombre": item.name,
                        "tipo": "carpeta" if item.is_dir() else clasificar_tipo_archivo(item),
                        "tamano_kb": round(item.stat().st_size / 1024.0, 1) if item.is_file() else 0.0,
                    })
            except PermissionError as exc:
                return {"ok": False, "herramienta": "Leer()", "error": f"Sin permiso de Windows para listar {p}: {exc}"}
            self._registrar("Leer()", "verde", str(p), True, f"Carpeta listada ({len(elementos)} elementos)")
            return {"ok": True, "herramienta": "Leer()", "nivel": "verde", "tipo": "carpeta", "ruta": str(p.resolve()), "elementos": elementos}

        tipo = clasificar_tipo_archivo(p)
        tam = p.stat().st_size
        if tipo == "foto":
            info = extraer_foto(p)
            res = {"ok": True, "herramienta": "Leer()", "nivel": "verde", "tipo": "foto", "ruta": str(p.resolve()), "tamano_kb": round(tam / 1024.0, 1), "contenido": info["contexto"]}
        elif tipo == "video":
            info = extraer_video(p, max_frames=1)
            res = {"ok": True, "herramienta": "Leer()", "nivel": "verde", "tipo": "video", "ruta": str(p.resolve()), "tamano_kb": round(tam / 1024.0, 1), "contenido": info["contexto"], "duracion_s": info["duracion_s"]}
        elif tipo == "pdf":
            info = extraer_pdf(p)
            txt = info["texto"] or f"PDF sin texto plano extraíble (posiblemente escaneado; {len(info['imagenes_b64'])} imágenes detectadas)."
            res = {"ok": True, "herramienta": "Leer()", "nivel": "verde", "tipo": "pdf", "ruta": str(p.resolve()), "tamano_kb": round(tam / 1024.0, 1), "contenido": txt[:bytes_max]}
        elif p.suffix.lower() in {".docx", ".xlsx", ".pptx"}:
            txt = extraer_office_o_texto(p)
            res = {"ok": True, "herramienta": "Leer()", "nivel": "verde", "tipo": "documento", "ruta": str(p.resolve()), "tamano_kb": round(tam / 1024.0, 1), "contenido": txt[:bytes_max]}
        else:
            crudo = p.read_bytes()[:bytes_max]
            try:
                txt = crudo.decode("utf-8")
            except UnicodeDecodeError:
                txt = crudo.decode("latin-1", errors="replace")
            lineas = txt.splitlines()
            ini = max(1, int(linea_inicio))
            fin = min(len(lineas), ini - 1 + max(1, int(max_lineas)))
            corte = "\n".join(f"{i}: {lineas[i - 1]}" for i in range(ini, fin + 1))
            res = {
                "ok": True,
                "herramienta": "Leer()",
                "nivel": "verde",
                "tipo": tipo,
                "ruta": str(p.resolve()),
                "tamano_kb": round(tam / 1024.0, 1),
                "total_lineas": len(lineas),
                "rango": f"{ini}-{fin}",
                "contenido": corte,
            }

        self._registrar("Leer()", "verde", str(p.resolve()), True, f"Leído {tipo} ({round(tam / 1024.0, 1)} KB)")
        return res

    # ------------------------------------------------------------------
    # 2. Buscar() — EmbeddingGemma 2 multimodal + búsqueda rápida en disco
    # ------------------------------------------------------------------
    def Buscar(
        self,
        consulta: str,
        carpeta: str | None = None,
        tipo: str = "todos",
        limite: int = 10,
        usar_embedding: bool = True,
        imagen_ruta: str | None = None,
        indexar_carpeta: bool = False,
    ) -> dict[str, Any]:
        if not self.politica.get("permisos", {}).get("Buscar", True):
            return {"ok": False, "herramienta": "Buscar()", "error": "El permiso Buscar() está desactivado en el Sandbox."}

        t0 = time.perf_counter()
        if indexar_carpeta and carpeta:
            self.buscador.indexar_carpetas([carpeta], max_archivos=300)

        resultados_sem: list[dict[str, Any]] = []
        meta_emb: dict[str, Any] = {}
        if usar_embedding:
            try:
                est = self.buscador.estadisticas()
                if est["total_archivos"] > 0 or imagen_ruta:
                    r_emb = self.buscador.buscar(
                        consulta=consulta, imagen_ruta=imagen_ruta, tipo=tipo, carpeta=carpeta, limite=limite,
                    )
                    if r_emb.get("ok"):
                        resultados_sem = r_emb.get("resultados", [])
                        meta_emb = {
                            "embed_ms": r_emb.get("embed_ms"),
                            "busqueda_ms": r_emb.get("busqueda_ms"),
                            "vectores_evaluados": r_emb.get("vectores_evaluados", 0),
                        }
            except Exception as exc:
                meta_emb = {"aviso_embedding": str(exc)}

        # Respaldo instantáneo por nombre/carpeta en disco si hay pocos resultados semánticos o se indicó carpeta sin indexar
        resultados_disco: list[dict[str, Any]] = []
        vistos = {r["ruta"].lower() for r in resultados_sem}
        if len(resultados_sem) < limite and consulta.strip():
            palabras = [w.lower() for w in re.findall(r"[A-Za-zÁÉÍÓÚáéíóúÑñ0-9_.\-]{2,}", consulta)]
            raices = [Path(carpeta)] if carpeta else [Path(c) for c in self.politica.get("carpetas_rapidas_pc", []) if Path(c).exists()]
            tipo_f = (tipo or "todos").strip().lower()
            revisados = 0
            for raiz in raices:
                if len(resultados_sem) + len(resultados_disco) >= limite or revisados >= 15000:
                    break
                for dp, dirnames, filenames in os.walk(raiz):
                    dp_p = Path(dp)
                    dirnames[:] = [d for d in dirnames if not es_ruta_excluida(dp_p / d)]
                    for fn in filenames:
                        revisados += 1
                        if revisados > 15000:
                            break
                        p = dp_p / fn
                        if es_ruta_excluida(p):
                            continue
                        tp = clasificar_tipo_archivo(p)
                        if tipo_f != "todos" and tp != tipo_f:
                            continue
                        texto_ruta = str(p).lower()
                        hits = sum(1 for w in palabras if w in texto_ruta)
                        if hits > 0 and str(p).lower() not in vistos:
                            vistos.add(str(p).lower())
                            try:
                                tam_kb = round(p.stat().st_size / 1024.0, 1)
                            except OSError:
                                tam_kb = 0.0
                            resultados_disco.append({
                                "ruta": str(p),
                                "nombre": p.name,
                                "carpeta": str(p.parent),
                                "tipo": tp,
                                "tamano_kb": tam_kb,
                                "subtipo": "nombre_disco",
                                "etiqueta": "coincidencia en disco",
                                "similitud": round(min(0.95, 0.45 + 0.15 * hits), 4),
                                "score": round(0.45 + 0.15 * hits, 4),
                                "contexto": f"Encontrado rápido en disco: {p}",
                            })
                            if len(resultados_sem) + len(resultados_disco) >= limite:
                                break

        combinados = (resultados_sem + sorted(resultados_disco, key=lambda x: x["score"], reverse=True))[:limite]
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        self._registrar("Buscar()", "verde", consulta or str(imagen_ruta), True, f"{len(combinados)} resultados en {dt_ms} ms")
        return {
            "ok": True,
            "herramienta": "Buscar()",
            "nivel": "verde",
            "consulta": consulta,
            "tipo": tipo,
            "carpeta": carpeta,
            "tiempo_ms": dt_ms,
            "embedding_gemma2": meta_emb,
            "resultados": combinados,
        }

    # ------------------------------------------------------------------
    # 3. Crear()
    # ------------------------------------------------------------------
    def Crear(
        self,
        ruta: str | Path,
        contenido: str = "",
        tipo: str = "archivo",
        sobrescribir: bool = False,
    ) -> dict[str, Any]:
        if not self.politica.get("permisos", {}).get("Crear", True):
            return {"ok": False, "herramienta": "Crear()", "error": "El permiso Crear() está desactivado en el Sandbox."}

        p = Path(os.path.expandvars(os.path.expanduser(str(ruta).strip().strip('"\''))))
        bloqueo = self._validar_alcance(p, escritura=True)
        if bloqueo:
            self._registrar("Crear()", "rojo", str(p), False, bloqueo)
            return {"ok": False, "herramienta": "Crear()", "nivel": "rojo", "error": bloqueo}

        if tipo.strip().lower() == "carpeta":
            p.mkdir(parents=True, exist_ok=True)
            self._registrar("Crear()", "verde", str(p.resolve()), True, "Carpeta creada")
            return {"ok": True, "herramienta": "Crear()", "nivel": "verde", "tipo": "carpeta", "ruta": str(p.resolve())}

        respaldo_id = ""
        nivel = "verde"
        if p.exists():
            if not sobrescribir:
                msg = f"El archivo ya existe: {p}. Pasa sobrescribir=True si quieres reemplazarlo (con respaldo automático)."
                self._registrar("Crear()", "amarillo", str(p), False, msg)
                return {"ok": False, "herramienta": "Crear()", "nivel": "amarillo", "error": msg}
            nivel = "amarillo"
            if self.politica.get("respaldo_automatico_al_editar", True) and p.is_file():
                respaldo_id = self._crear_respaldo(p)["id"]

        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(contenido, encoding="utf-8")
        self._registrar("Crear()", nivel, str(p.resolve()), True, f"Archivo creado ({len(contenido)} chars)", respaldo_id)
        return {
            "ok": True,
            "herramienta": "Crear()",
            "nivel": nivel,
            "tipo": "archivo",
            "ruta": str(p.resolve()),
            "bytes": p.stat().st_size,
            "respaldo_id": respaldo_id or None,
        }

    # ------------------------------------------------------------------
    # 4. Editar() — siempre con respaldo automático reversible
    # ------------------------------------------------------------------
    def Editar(
        self,
        ruta: str | Path,
        buscar: str | None = None,
        reemplazar: str | None = None,
        contenido_nuevo: str | None = None,
        todas: bool = False,
    ) -> dict[str, Any]:
        if not self.politica.get("permisos", {}).get("Editar", True):
            return {"ok": False, "herramienta": "Editar()", "error": "El permiso Editar() está desactivado en el Sandbox."}

        p = Path(os.path.expandvars(os.path.expanduser(str(ruta).strip().strip('"\''))))
        bloqueo = self._validar_alcance(p, escritura=True)
        if bloqueo:
            self._registrar("Editar()", "rojo", str(p), False, bloqueo)
            return {"ok": False, "herramienta": "Editar()", "nivel": "rojo", "error": bloqueo}

        if not p.is_file():
            msg = f"No existe el archivo para editar: {p}"
            self._registrar("Editar()", "amarillo", str(p), False, msg)
            return {"ok": False, "herramienta": "Editar()", "error": msg}

        original = p.read_text(encoding="utf-8", errors="replace")
        if contenido_nuevo is not None:
            actualizado = contenido_nuevo
            reemplazos = 1
        elif buscar is not None and reemplazar is not None:
            if buscar not in original:
                msg = "No encontré el texto exacto a reemplazar dentro del archivo."
                self._registrar("Editar()", "amarillo", str(p.resolve()), False, msg)
                return {"ok": False, "herramienta": "Editar()", "error": msg}
            if todas:
                reemplazos = original.count(buscar)
                actualizado = original.replace(buscar, reemplazar)
            else:
                reemplazos = 1
                actualizado = original.replace(buscar, reemplazar, 1)
        else:
            return {"ok": False, "herramienta": "Editar()", "error": "Indica (buscar, reemplazar) o contenido_nuevo."}

        respaldo_id = ""
        if self.politica.get("respaldo_automatico_al_editar", True):
            respaldo_id = self._crear_respaldo(p)["id"]

        p.write_text(actualizado, encoding="utf-8")
        self._registrar("Editar()", "amarillo", str(p.resolve()), True, f"{reemplazos} cambio(s) aplicado(s)", respaldo_id)
        return {
            "ok": True,
            "herramienta": "Editar()",
            "nivel": "amarillo",
            "ruta": str(p.resolve()),
            "reemplazos": reemplazos,
            "respaldo_id": respaldo_id or None,
            "nota": f"Respaldo guardado en el Sandbox (ID: {respaldo_id}). Puedes revertir con Restaurar('{respaldo_id}')." if respaldo_id else "",
        }

    def Restaurar(self, respaldo_id: str) -> dict[str, Any]:
        meta_p = self.respaldos_dir / respaldo_id.strip() / "meta.json"
        if not meta_p.is_file():
            return {"ok": False, "herramienta": "Restaurar()", "error": f"No encontré el respaldo '{respaldo_id}'."}
        meta = json.loads(meta_p.read_text(encoding="utf-8"))
        shutil.copy2(meta["copia"], meta["origen"])
        self._registrar("Restaurar()", "amarillo", meta["origen"], True, f"Restaurado desde {respaldo_id}", respaldo_id)
        return {"ok": True, "herramienta": "Restaurar()", "ruta": meta["origen"], "respaldo_id": respaldo_id}

    # ------------------------------------------------------------------
    # 5. Ejecutar() — PowerShell controlado con barrera de seguridad en español mexicano
    # ------------------------------------------------------------------
    def _evaluar_riesgo_comando(self, comando: str) -> tuple[str, str]:
        low = comando.lower()
        for patron, motivo in _PATRONES_ROJOS_COMANDO:
            if re.search(patron, low):
                return "rojo", motivo
        if self.politica.get("proteger_privacidad_y_secretos", True):
            for pat in ("datos_salud", "health_connect", ".env", "id_rsa"):
                if pat in low:
                    return "rojo", f"Acceso a ruta privada/sensible ({pat})"
        return "verde", "Comando permitido dentro del Sandbox"

    def Ejecutar(
        self,
        comando: str,
        carpeta: str | None = None,
        tiempo_max_s: int | None = None,
        confirmar_riesgo: bool = False,
    ) -> dict[str, Any]:
        if not self.politica.get("permisos", {}).get("Ejecutar", True):
            return {"ok": False, "herramienta": "Ejecutar()", "error": "El permiso Ejecutar() está desactivado en el Sandbox."}

        cmd = str(comando or "").strip()
        if not cmd:
            return {"ok": False, "herramienta": "Ejecutar()", "error": "Escribe el comando que quieres ejecutar."}

        nivel, motivo = self._evaluar_riesgo_comando(cmd)
        if nivel == "rojo" and not confirmar_riesgo:
            msg = (
                f"Freno de seguridad del Sandbox (Nivel Rojo): detecté '{motivo}'. "
                "No lo ejecuté para proteger tu PC. Si de verdad quieres correrlo, autorízalo con confirmar_riesgo=True."
            )
            self._registrar("Ejecutar()", "rojo", cmd, False, motivo)
            return {"ok": False, "herramienta": "Ejecutar()", "nivel": "rojo", "requiere_confirmacion": True, "motivo": motivo, "error": msg}

        cwd = Path(carpeta) if carpeta else ROOT_MATICK
        if not cwd.is_dir():
            cwd = ROOT_MATICK
        timeout = max(2, min(int(tiempo_max_s or self.politica.get("tiempo_max_ejecutar_s", 30)), 180))

        t0 = time.perf_counter()
        creation = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd],
                cwd=str(cwd),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=creation,
            )
            dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            out = (proc.stdout or "")[:16000]
            err = (proc.stderr or "")[:6000]
            ok = proc.returncode == 0
            self._registrar("Ejecutar()", nivel, cmd, ok, f"exit={proc.returncode} ({dur_ms} ms)")
            return {
                "ok": ok,
                "herramienta": "Ejecutar()",
                "nivel": nivel,
                "comando": cmd,
                "carpeta": str(cwd),
                "codigo_salida": proc.returncode,
                "duracion_ms": dur_ms,
                "salida": out.strip(),
                "error_stderr": err.strip(),
            }
        except subprocess.TimeoutExpired:
            msg = f"Tiempo agotado ({timeout} s) ejecutando el comando en el Sandbox."
            self._registrar("Ejecutar()", "amarillo", cmd, False, msg)
            return {"ok": False, "herramienta": "Ejecutar()", "nivel": "amarillo", "error": msg}

    # ------------------------------------------------------------------
    # Estado, bitácora y despachador directo para Tal (sintaxis y español mexicano)
    # ------------------------------------------------------------------
    def estado(self) -> dict[str, Any]:
        ultimas = self.ultimas_acciones(8)
        n_resp = len(list(self.respaldos_dir.iterdir())) if self.respaldos_dir.is_dir() else 0
        return {
            "ok": True,
            "sandbox_dir": str(self.sandbox_dir),
            "politica": self.politica,
            "respaldos_disponibles": n_resp,
            "embedding_gemma2": self.buscador.estadisticas(),
            "ultimas_acciones": ultimas,
        }

    def ultimas_acciones(self, n: int = 12) -> list[dict[str, Any]]:
        if not self.bitacora_path.is_file():
            return []
        lineas = self.bitacora_path.read_text(encoding="utf-8", errors="ignore").splitlines()[-n:]
        out = []
        for ln in lineas:
            try:
                out.append(json.loads(ln))
            except json.JSONDecodeError:
                pass
        return out

    def ejecutar_accion_json(self, req: dict[str, Any]) -> dict[str, Any]:
        accion = str(req.get("accion") or req.get("herramienta") or "").strip().lower().rstrip("()")
        if accion == "leer":
            return self.Leer(req.get("ruta", ""), req.get("linea_inicio", 1), req.get("max_lineas", 180))
        if accion == "buscar":
            return self.Buscar(
                consulta=str(req.get("consulta") or ""),
                carpeta=req.get("carpeta"),
                tipo=str(req.get("tipo") or "todos"),
                limite=int(req.get("limite") or 10),
                usar_embedding=bool(req.get("usar_embedding", True)),
                imagen_ruta=req.get("imagen_ruta"),
                indexar_carpeta=bool(req.get("indexar_carpeta", False)),
            )
        if accion == "crear":
            return self.Crear(
                ruta=req.get("ruta", ""),
                contenido=str(req.get("contenido") or ""),
                tipo=str(req.get("tipo") or "archivo"),
                sobrescribir=bool(req.get("sobrescribir", False)),
            )
        if accion == "editar":
            return self.Editar(
                ruta=req.get("ruta", ""),
                buscar=req.get("buscar"),
                reemplazar=req.get("reemplazar"),
                contenido_nuevo=req.get("contenido_nuevo"),
                todas=bool(req.get("todas", False)),
            )
        if accion == "ejecutar":
            return self.Ejecutar(
                comando=str(req.get("comando") or ""),
                carpeta=req.get("carpeta"),
                tiempo_max_s=req.get("tiempo_max_s"),
                confirmar_riesgo=bool(req.get("confirmar_riesgo", False)),
            )
        if accion == "restaurar":
            return self.Restaurar(str(req.get("respaldo_id") or ""))
        if accion == "indexar":
            carpetas = req.get("carpetas") or self.politica.get("carpetas_rapidas_pc", [])
            return self.buscador.indexar_carpetas(carpetas, max_archivos=int(req.get("max_archivos") or 400))
        if accion == "politica":
            return self.actualizar_politica(dict(req.get("cambios") or {}))
        if accion in ("estado", "bitacora"):
            return self.estado()
        return {"ok": False, "error": f"Acción de Sandbox no reconocida: {accion}"}

    @staticmethod
    def _parsear_llamada_funcion(texto: str) -> tuple[str, list[Any], dict[str, Any]] | None:
        m = re.fullmatch(r"\s*(Leer|Buscar|Crear|Editar|Ejecutar|Restaurar)\s*\((.*)\)\s*", texto, re.S)
        if not m:
            return None
        fn = m.group(1)
        try:
            nodo = ast.parse(texto.strip(), mode="eval").body
            if isinstance(nodo, ast.Call):
                args = [ast.literal_eval(a) for a in nodo.args]
                kwargs = {kw.arg: ast.literal_eval(kw.value) for kw in nodo.keywords if kw.arg}
                return fn, args, kwargs
        except Exception:
            # Si viene sin comillas (ej. Buscar(fotos de moto)), tomar el argumento literal
            crudo = m.group(2).strip().strip("\"'")
            return fn, [crudo] if crudo else [], {}
        return None

    def formatear_respuesta_mx(self, res: dict[str, Any]) -> str:
        herr = res.get("herramienta", "Sandbox")
        if not res.get("ok"):
            return f"**[{herr}]** {res.get('error', 'No se pudo completar la acción.')}"

        if herr == "Buscar()":
            items = res.get("resultados", [])
            emb = res.get("embedding_gemma2") or {}
            extra = f" · EmbeddingGemma 2 ({emb['vectores_evaluados']} vectores, {emb.get('busqueda_ms', 0)} ms)" if emb.get("vectores_evaluados") else ""
            if not items:
                return f"**[Buscar()]** No encontré coincidencias para `{res.get('consulta')}` ({res.get('tiempo_ms')} ms{extra}). Usa `/indexar` para indexar tus carpetas con EmbeddingGemma 2."
            lineas = [f"**[Buscar()]** {len(items)} resultado(s) en `{res.get('tiempo_ms')} ms`{extra}:"]
            for i, it in enumerate(items[:8], 1):
                lineas.append(f"{i}. **[{it['tipo']}]** `{it['ruta']}` *(sim {it['similitud']} · {it['etiqueta']})*\n   {it['contexto'][:180]}")
            return "\n".join(lineas)

        if herr == "Leer()":
            if res.get("tipo") == "carpeta":
                els = res.get("elementos", [])
                lista = "\n".join(f"- [{e['tipo']}] `{e['nombre']}`" for e in els[:30])
                return f"**[Leer()]** Carpeta `{res['ruta']}` ({len(els)} elementos):\n{lista}"
            return f"**[Leer()]** `{res['ruta']}` (`{res['tipo']}`, `{res['tamano_kb']} KB`):\n```\n{res.get('contenido', '')[:2500]}\n```"

        if herr == "Crear()":
            nota = f" · Respaldo previo: `{res['respaldo_id']}`" if res.get("respaldo_id") else ""
            return f"**[Crear()]** Listo: `{res['ruta']}` ({res.get('tipo')}{nota})."

        if herr == "Editar()":
            return f"**[Editar()]** Edité `{res['ruta']}` ({res.get('reemplazos')} cambio(s)). {res.get('nota', '')}".strip()

        if herr == "Ejecutar()":
            sal = res.get("salida") or "(sin salida)"
            err = f"\nStderr:\n```\n{res['error_stderr'][:800]}\n```" if res.get("error_stderr") else ""
            return f"**[Ejecutar()]** Código `{res['codigo_salida']}` en `{res['duracion_ms']} ms`:\n```\n{sal[:2500]}\n```{err}"

        if herr == "Restaurar()":
            return f"**[Restaurar()]** Regresé `{res['ruta']}` al respaldo `{res['respaldo_id']}`."

        return json.dumps(res, indent=2, ensure_ascii=False)

    def intentar_manejar_mensaje(self, mensaje: str) -> tuple[str, dict[str, Any]] | None:
        """Detecta llamadas directas `Leer()/Buscar()/Crear()/Editar()/Ejecutar()` o comandos `/sandbox` y `/indexar`."""
        txt = mensaje.strip()
        if not txt:
            return None

        # 1. Sintaxis de función exacta: Leer(...), Buscar(...), Crear(...), Editar(...), Ejecutar(...), Restaurar(...)
        llamada = self._parsear_llamada_funcion(txt)
        if llamada is not None:
            fn, args, kwargs = llamada
            metodo = getattr(self, fn)
            res = metodo(*args, **kwargs)
            return self.formatear_respuesta_mx(res), res

        # 2. Comandos slash rápidos en español mexicano
        low = txt.lower()
        if low in ("/sandbox", "estado sandbox", "permisos de tal"):
            est = self.estado()
            pol = est["politica"]
            emb = est["embedding_gemma2"]
            perms = ", ".join(f"`{k}()`" for k, v in pol["permisos"].items() if v)
            resumen = (
                f"**Sandbox de Tal (Español Mexicano)**\n"
                f"- Modo: `{pol['modo']}` · Alcance: **{pol['alcance']}**\n"
                f"- Permisos activos: {perms}\n"
                f"- Protección Windows + Privacidad/Secretos: **Activa** · Respaldos en bóveda: `{est['respaldos_disponibles']}`\n"
                f"- **EmbeddingGemma 2**: `{emb['total_archivos']}` archivos indexados (`{emb['total_fragmentos_vectores']}` vectores FP16 · `{emb['vectores_fp16_mb']} MB`)\n"
                f"- Ejemplos: `Buscar(\"atardecer en la playa\")`, `Leer(\"C:\\IA\\Matick\\README.md\")`, `Crear(...)`, `Editar(...)`, `Ejecutar(\"Get-Date\")`, `/indexar C:\\Users\\danym\\Pictures`"
            )
            return resumen, est

        if low.startswith("/indexar"):
            resto = txt[8:].strip()
            carpetas = [c.strip().strip("\"'") for c in resto.split(";") if c.strip()] if resto else [
                c for c in self.politica.get("carpetas_rapidas_pc", []) if Path(c).exists()
            ]
            res = self.buscador.indexar_carpetas(carpetas, max_archivos=300)
            msg = (
                f"**[EmbeddingGemma 2 · Indexado listo]**\n"
                f"- Archivos nuevos/actualizados: **{res['archivos_indexados']}** · Sin cambios: `{res['archivos_sin_cambios']}` · Vectores: `{res['vectores_nuevos']}`\n"
                f"- Tiempo: `{res['tiempo_ms']} ms` · Total en índice: `{res['estado_indice']['total_archivos']}` archivos (`{res['estado_indice']['por_tipo']}`)"
            )
            return msg, res

        if low.startswith("/buscar "):
            res = self.Buscar(txt[8:].strip())
            return self.formatear_respuesta_mx(res), res
        if low.startswith("/leer "):
            res = self.Leer(txt[6:].strip())
            return self.formatear_respuesta_mx(res), res
        if low.startswith("/ejecutar "):
            res = self.Ejecutar(txt[10:].strip())
            return self.formatear_respuesta_mx(res), res

        # 3. Lenguaje natural muy claro para búsqueda multimodal en PC ("busca fotos de...", "busca en mi pc...")
        m_bus = re.match(
            r"^(?:tal[, ]+)?busca(?:me)?\s+(?:en\s+(?:mi\s+)?(?:pc|compu(?:tadora)?|disco)\s+)?(fotos?|im[aá]genes?|videos?|pdfs?|documentos?|audios?|archivos?)?\s*(?:de|sobre|con|llamad[oa]s?)?\s+(.+)$",
            txt,
            re.I,
        )
        if m_bus:
            tipo_raw = (m_bus.group(1) or "").lower()
            query = m_bus.group(2).strip()
            mapa_tipo = {
                "foto": "foto", "fotos": "foto", "imagen": "foto", "imágen": "foto", "imagenes": "foto", "imágenes": "foto",
                "video": "video", "videos": "video",
                "pdf": "pdf", "pdfs": "pdf",
                "documento": "documento", "documentos": "documento",
                "audio": "audio", "audios": "audio",
            }
            tipo_f = mapa_tipo.get(tipo_raw, "todos")
            if query:
                res = self.Buscar(query, tipo=tipo_f)
                return self.formatear_respuesta_mx(res), res

        return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Sandbox en español mexicano para Tal (Leer/Buscar/Crear/Editar/Ejecutar).")
    parser.add_argument("--estado", action="store_true")
    parser.add_argument("--eval", dest="expr", default="", help="Ej: Leer('C:\\IA\\Matick\\README.md')")
    args = parser.parse_args()

    sb = SandboxTal()
    try:
        if args.expr:
            out = sb.intentar_manejar_mensaje(args.expr)
            print(json.dumps(out[1] if out else {"ok": False, "error": "Expresión no reconocida"}, indent=2, ensure_ascii=False))
        else:
            print(json.dumps(sb.estado(), indent=2, ensure_ascii=False))
    finally:
        if sb._buscador is not None:
            sb._buscador.motor.detener()


if __name__ == "__main__":
    main()
