"""Entrenamiento explícito de un adaptador candidato de Gemma E2B."""
from __future__ import annotations

import json
import os
import random
import subprocess
import threading
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
LEGADO = Path(r"C:\IA\ENTRENAR MODELOS\Matick v4")
PYTHON = ROOT / "runtime" / "aprendizaje-local" / "venv" / "Scripts" / "python.exe"
DATOS = ROOT / "datos" / "entrenamiento-matick"
_lock = threading.Lock()
_proceso = None
_ultimo = None


def estado() -> str:
    global _proceso
    if _proceso is not None and _proceso.poll() is None:
        return f"Entrenamiento en curso. Registro: {_ultimo['log']}"
    if _proceso is not None:
        codigo = _proceso.returncode
        terminado = codigo == 0 and (_ultimo['adaptador'] / 'adapter_model.safetensors').is_file()
        return (f"Entrenamiento {'terminó' if terminado else 'falló o no produjo adaptador'} (código {codigo}). "
                f"Registro: {_ultimo['log']}. Adaptador esperado: {_ultimo['adaptador']}. "
                "El modelo activo no cambió; todavía hay que evaluar el candidato.")
    return ("Entrenador QLoRA local preparado sobre Gemma E2B base. Se requiere un archivo JSONL de ejemplos revisados. "
            "El modelo activo v5 solo está disponible aquí como GGUF; este entrenamiento no continúa sus pesos v5. "
            "No se recopilan conversaciones automáticamente ni se instala el adaptador.")


def _ejemplos(ruta: Path) -> list[dict]:
    if not ruta.is_file() or ruta.suffix.lower() != '.jsonl' or ruta.stat().st_size > 20_000_000:
        raise ValueError("Indica un JSONL local de ejemplos revisados de hasta 20 MB.")
    salida = []
    with ruta.open(encoding='utf-8') as archivo:
        for numero, linea in enumerate(archivo, 1):
            if not linea.strip():
                continue
            try:
                ejemplo = json.loads(linea)
            except ValueError as exc:
                raise ValueError(f"JSON inválido en línea {numero}.") from exc
            mensajes = ejemplo.get('messages') if isinstance(ejemplo, dict) else None
            if not isinstance(mensajes, list) or not any(isinstance(m, dict) and m.get('role') == 'user' and isinstance(m.get('content'), str) and m['content'].strip() for m in mensajes) or not any(isinstance(m, dict) and m.get('role') == 'assistant' and isinstance(m.get('content'), str) and m['content'].strip() for m in mensajes):
                raise ValueError(f"Línea {numero}: se necesitan mensajes de usuario y asistente con texto.")
            salida.append(ejemplo)
    if len(salida) < 10:
        raise ValueError("Se necesitan al menos 10 ejemplos para reservar una parte para validación.")
    return salida


def iniciar(ruta: str) -> str:
    global _proceso, _ultimo
    with _lock:
        if _proceso is not None and _proceso.poll() is None:
            raise ValueError("Ya hay un entrenamiento en curso.")
        if not PYTHON.is_file() or not (LEGADO / 'entrenar_adaptador.py').is_file() or not (LEGADO / 'base' / 'gemma-4-E2B-it' / 'model.safetensors').is_file():
            raise RuntimeError("Falta el entorno CUDA, el entrenador o la base Gemma E2B entrenable.")
        ejemplos = _ejemplos(Path(str(ruta or '')).expanduser().resolve())
        try:
            p = subprocess.run(['nvidia-smi', '--query-gpu=memory.free', '--format=csv,noheader,nounits'], capture_output=True, text=True, timeout=10, check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            libre = int(p.stdout.splitlines()[0].strip())
        except (OSError, ValueError, subprocess.SubprocessError, IndexError) as exc:
            raise RuntimeError("No pude verificar la memoria libre de la GPU NVIDIA.") from exc
        if libre < 7200:
            raise RuntimeError(f"Hay {libre} MB libres de GPU; este entrenamiento anterior llegó a 6.75 GB. Libera memoria y vuelve a intentarlo (mínimo 7200 MB).")
        nombre = time.strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:8]
        carpeta = DATOS / nombre
        carpeta.mkdir(parents=True, exist_ok=False)
        random.Random(20261123).shuffle(ejemplos)
        cantidad_val = max(1, len(ejemplos) // 10)
        for etiqueta, filas in [('entrenamiento', ejemplos[cantidad_val:]), ('validacion', ejemplos[:cantidad_val])]:
            (carpeta / (etiqueta + '.jsonl')).write_text(''.join(json.dumps(x, ensure_ascii=False) + '\n' for x in filas), encoding='utf-8')
        log = carpeta / 'entrenamiento.log'
        adaptador = LEGADO / 'adaptadores' / nombre
        cmd = [str(PYTHON), '-u', str(LEGADO / 'entrenar_adaptador.py'), '--datos', str(carpeta / 'entrenamiento.jsonl'), '--epocas', '1', '--rango', '8', '--max-tokens', '512', '--nombre', nombre]
        with log.open('w', encoding='utf-8') as salida:
            _proceso = subprocess.Popen(cmd, cwd=str(LEGADO), stdout=salida, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), env={**os.environ, 'PYTHONUTF8': '1'})
        _ultimo = {'log': log, 'adaptador': adaptador}
        return (f"Entrenamiento iniciado sobre Gemma E2B base, no sobre los pesos v5. "
                f"Ejemplos: {len(ejemplos)-cantidad_val} para entrenar y {cantidad_val} reservados. "
                f"Registro: {log}. El conjunto reservado aún debe evaluarse; nada se instala automáticamente.")
