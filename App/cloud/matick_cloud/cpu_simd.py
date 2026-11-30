"""Kernels SIMD nativos (OpenBLAS AVX2+FMA3 con bloqueo L1/L2/L3 y math.sumprod en C).

Aprovecha la DLL OpenBLAS compilada con AVX2/FMA3 presente en el venv local de Matick
para acelerar productos punto y búsquedas por similitud de coseno directamente desde Python 3.15
acotando los bloques al tamaño de caché L2/L3 del procesador.
"""
from __future__ import annotations

from array import array
import ctypes
import math
import os
from pathlib import Path
import struct
import threading
from typing import Any, Sequence

BLOQUE_FILAS = 512  # 512 × 768 × 4 B = 1.5 MiB: cabe en L2 (3 MiB); L1 aloja query/salida.
_INIT_LOCK = threading.Lock()
_INICIALIZADO = False
_LIB: ctypes.CDLL | None = None
_SGEMV: Any = None
_CORENAME = ""
_CONFIG = ""
_DLL_PATH = ""
_HILOS_PCORE = 6


def _detectar_hilos_pcore() -> int:
    env_val = os.environ.get("MATICK_CPU_PCORES") or os.environ.get("OMP_NUM_THREADS")
    if env_val and env_val.isdigit():
        return max(1, min(int(env_val), os.cpu_count() or 16))
    try:
        from . import gpu_ram_tuner
        _, p_count = gpu_ram_tuner.pcores_cpu_mask()
        if p_count > 0:
            return p_count
    except Exception:  # noqa: BLE001
        pass
    return max(2, min(6, (os.cpu_count() or 8)))


def _buscar_openblas_dll() -> Path | None:
    raiz = Path(__file__).resolve().parents[3]
    libs_dir = raiz / "runtime" / "aprendizaje-local" / "venv" / "Lib" / "site-packages" / "numpy.libs"
    if not libs_dir.is_dir():
        return None
    candidatos = sorted(libs_dir.glob("libscipy_openblas64_*.dll"))
    return candidatos[0] if candidatos else None


def _asegurar_inicializado() -> None:
    global _INICIALIZADO, _LIB, _SGEMV, _CORENAME, _CONFIG, _DLL_PATH, _HILOS_PCORE
    if _INICIALIZADO:
        return
    with _INIT_LOCK:
        if _INICIALIZADO:
            return
        _HILOS_PCORE = _detectar_hilos_pcore()
        dll = _buscar_openblas_dll()
        if dll is not None:
            try:
                lib = ctypes.CDLL(str(dll))
                sgemv = getattr(lib, "scipy_cblas_sgemv64_", None)
                if sgemv is not None:
                    sgemv.argtypes = [
                        ctypes.c_int,                    # Order: CblasRowMajor (101)
                        ctypes.c_int,                    # TransA: CblasNoTrans (111)
                        ctypes.c_int64,                  # M
                        ctypes.c_int64,                  # N
                        ctypes.c_float,                  # alpha
                        ctypes.POINTER(ctypes.c_float),  # A
                        ctypes.c_int64,                  # lda
                        ctypes.POINTER(ctypes.c_float),  # X
                        ctypes.c_int64,                  # incX
                        ctypes.c_float,                  # beta
                        ctypes.POINTER(ctypes.c_float),  # Y
                        ctypes.c_int64,                  # incY
                    ]
                    sgemv.restype = None

                    set_threads = getattr(lib, "scipy_openblas_set_num_threads64_", None)
                    if set_threads is not None:
                        set_threads.argtypes = [ctypes.c_int]
                        set_threads.restype = None
                        set_threads(int(_HILOS_PCORE))

                    get_core = getattr(lib, "scipy_openblas_get_corename64_", None)
                    if get_core is not None:
                        get_core.restype = ctypes.c_char_p
                        _CORENAME = (get_core() or b"").decode("utf-8", "replace")

                    get_cfg = getattr(lib, "scipy_openblas_get_config64_", None)
                    if get_cfg is not None:
                        get_cfg.restype = ctypes.c_char_p
                        _CONFIG = (get_cfg() or b"").decode("utf-8", "replace")

                    _LIB = lib
                    _SGEMV = sgemv
                    _DLL_PATH = str(dll)
            except OSError:
                _LIB = None
                _SGEMV = None
        _INICIALIZADO = True


def dot_f32(a: Sequence[float], b: Sequence[float]) -> float:
    """Producto punto rápido usando math.sumprod en C nativo."""
    if len(a) == len(b):
        return float(math.sumprod(a, b))
    n = min(len(a), len(b))
    return float(math.sumprod(a[:n], b[:n]))


def norm_f32(v: Sequence[float]) -> float:
    """Norma euclidiana L2 usando math.sumprod en C nativo (devuelve 1.0 si es vector nulo)."""
    return math.sqrt(math.sumprod(v, v)) or 1.0


def _sgemv_bloque(q_ptr: Any, dim: int, mat_buf: array, filas: int) -> list[float]:
    y_buf = array("f", [0.0]) * filas
    m_ptr = (ctypes.c_float * (filas * dim)).from_buffer(mat_buf)
    y_ptr = (ctypes.c_float * filas).from_buffer(y_buf)
    _SGEMV(101, 111, filas, dim, 1.0, m_ptr, dim, q_ptr, 1, 0.0, y_ptr, 1)
    return list(y_buf)


class MatrizSimd:
    """Matriz float32 preempaquetada por bloques L2/L3 para sgemv AVX2+FMA3."""

    __slots__ = ("dim", "filas", "_bloques", "_irregulares")

    def __init__(self, vectors: Sequence[Sequence[float]], dim: int | None = None) -> None:
        self.filas = len(vectors)
        self.dim = int(dim) if dim is not None else (len(vectors[0]) if vectors else 0)
        self._bloques: list[tuple[array, int]] = []
        self._irregulares: list[tuple[float, ...]] | None = None
        if self.filas == 0 or self.dim <= 0:
            return
        if not all(len(v) == self.dim for v in vectors):
            self._irregulares = [tuple(float(x) for x in v) for v in vectors]
            return
        for inicio in range(0, self.filas, BLOQUE_FILAS):
            sub = vectors[inicio:inicio + BLOQUE_FILAS]
            mat_buf = array("f")
            for fila in sub:
                mat_buf.extend(fila)
            self._bloques.append((mat_buf, len(sub)))

    @classmethod
    def desde_f16_blobs(cls, blobs: Sequence[bytes | bytearray | memoryview], dim: int = 768) -> "MatrizSimd":
        """Desempaca blobs float16 una sola vez a bloques float32 alineados para consultas repetidas."""
        obj = cls.__new__(cls)
        obj.dim = int(dim)
        obj.filas = len(blobs)
        obj._bloques = []
        obj._irregulares = None
        if obj.filas == 0 or obj.dim <= 0:
            return obj
        esperado = obj.dim * 2
        if not all(isinstance(b, (bytes, bytearray, memoryview)) and len(b) == esperado for b in blobs):
            obj._irregulares = [struct.unpack("<%de" % (len(b) // 2), b) for b in blobs]
            return obj
        unpack = struct.Struct("<%de" % obj.dim).unpack
        for inicio in range(0, obj.filas, BLOQUE_FILAS):
            sub = blobs[inicio:inicio + BLOQUE_FILAS]
            mat_buf = array("f")
            for b in sub:
                mat_buf.extend(unpack(b))
            obj._bloques.append((mat_buf, len(sub)))
        return obj

    def dot(self, query: Sequence[float]) -> list[float]:
        """Calcula productos punto contra toda la matriz preempaquetada en bloques L2/L3."""
        if self.filas == 0:
            return []
        if self._irregulares is not None:
            return [dot_f32(query, fila) for fila in self._irregulares]
        if self.dim == 0:
            return [0.0] * self.filas
        if len(query) != self.dim:
            qt = tuple(query)
            out: list[float] = []
            for mat_buf, filas_b in self._bloques:
                mv = memoryview(mat_buf)
                for i in range(filas_b):
                    ini = i * self.dim
                    out.append(dot_f32(qt, mv[ini:ini + self.dim]))
            return out
        _asegurar_inicializado()
        if _SGEMV is not None and self.filas >= BLOQUE_FILAS:
            q_buf = array("f", query)
            q_ptr = (ctypes.c_float * self.dim).from_buffer(q_buf)
            salida: list[float] = []
            for mat_buf, filas_b in self._bloques:
                salida.extend(_sgemv_bloque(q_ptr, self.dim, mat_buf, filas_b))
            return salida
        qt = tuple(query)
        salida = []
        for mat_buf, filas_b in self._bloques:
            mv = memoryview(mat_buf)
            for i in range(filas_b):
                ini = i * self.dim
                salida.append(float(math.sumprod(qt, mv[ini:ini + self.dim])))
        return salida


def batch_dot_f32(query: Sequence[float], vectors: Sequence[Sequence[float]] | MatrizSimd) -> list[float]:
    """Usa OpenBLAS AVX2+FMA3 con MatrizSimd preempaquetada o math.sumprod en C para lotes ad-hoc."""
    if isinstance(vectors, MatrizSimd):
        return vectors.dot(query)
    if not vectors:
        return []
    dim = len(query)
    if dim == 0:
        return [0.0] * len(vectors)
    qt = tuple(query)
    try:
        return [float(math.sumprod(qt, v)) for v in vectors]
    except ValueError:
        return [dot_f32(qt, v) for v in vectors]


def batch_dot_f16_blobs(query: Sequence[float], blobs: Sequence[bytes], dim: int = 768) -> list[float]:
    """Desempaca blobs float16 little-endian y calcula producto punto con math.sumprod en C nativo."""
    if not blobs:
        return []
    esperado = dim * 2
    qt = tuple(query)
    unpack = struct.Struct("<%de" % dim).unpack if dim > 0 else None
    if unpack is not None and len(qt) == dim:
        try:
            return [float(math.sumprod(qt, unpack(b))) for b in blobs]
        except (struct.error, TypeError, ValueError):
            pass
    out: list[float] = []
    for b in blobs:
        vec = struct.unpack("<%de" % (len(b) // 2), b)
        out.append(dot_f32(qt, vec))
    return out


def info_simd() -> dict[str, Any]:
    """Estado del kernel SIMD AVX2/FMA3 para diagnóstico."""
    _asegurar_inicializado()
    return {
        "disponible": _SGEMV is not None,
        "backend": "openblas-avx2-fma3" if _SGEMV is not None else "python-math-sumprod",
        "dll": _DLL_PATH,
        "corename": _CORENAME,
        "config": _CONFIG,
        "hilos_pcore": _HILOS_PCORE,
        "bloque_filas_l2_l3": BLOQUE_FILAS,
        "fallback": "math.sumprod",
    }
