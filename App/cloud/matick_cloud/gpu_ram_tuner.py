"""Afinación automática de GPU y RAM para modelos IA de Matick Studio LM.

Diseñado para aprovechar al ~99 % la NVIDIA RTX 5060 (8 GB VRAM) durante el cómputo
sin desbordar ni sobresaturar los 32 GB de RAM ni activar contextos inviables (98K–131K)
en modelos locales, auxiliares o MoE pesados.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import ctypes
import ctypes.wintypes as wt
from functools import lru_cache
import os
import sqlite3
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DEFAULT_VRAM_TOTAL_MIB = 8151
FIT_TARGET_MIB_GPU_MAX = 320
FIT_TARGET_MIB_FLUIDO = 1650
_PRECALENTADO_LOCK = threading.Lock()
_PRECALENTADO: dict[tuple[str, int], float] = {}
_CACHE_CONFIGURADO_RAICES: set[str] = set()


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wt.DWORD),
        ("dwMemoryLoad", wt.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("sullAvailExtendedVirtual", ctypes.c_uint64),
    ]


def dram_estado_mib() -> tuple[int, int]:
    """Devuelve (total_mib, disponible_mib) de la memoria DRAM del sistema."""
    if os.name == "nt":
        try:
            st = _MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                tot = max(1024, int(st.ullTotalPhys // (1024 * 1024)))
                avail = max(256, int(st.ullAvailPhys // (1024 * 1024)))
                return tot, avail
        except Exception:  # noqa: BLE001
            pass
    return 32768, 16384


def cache_ram_llama_mib(es_embedding: bool = False) -> int:
    """Presupuesto seguro de caché de prompts en DRAM (--cache-ram) para llama-server."""
    tot_mib, avail_mib = dram_estado_mib()
    if es_embedding:
        if tot_mib >= 20480 and avail_mib >= 4096:
            return 2048
        return max(512, min(2048, int(avail_mib * 0.12)))
    if tot_mib >= 24576 and avail_mib >= 10240:
        return 8192
    return max(2048, min(8192, int(avail_mib * 0.25)))


@lru_cache(maxsize=1)
def perfil_cpu_hardware() -> dict[str, Any]:
    """Lee topología híbrida (P-Cores/E-Cores), cachés L1D/L1I/L2/L3 e ISA activas desde Win32."""
    total_cores = max(1, int(os.cpu_count() or 10))
    pcores = max(2, min(6, total_cores - 2)) if total_cores > 4 else total_cores
    ecores = max(0, total_cores - pcores)
    pcore_mask, detected_p = pcores_cpu_mask()
    all_mask = hex((1 << total_cores) - 1) if total_cores <= 64 else None
    l1d_p_kb, l1d_e_kb, l1i_kb, l2_p_kb, l2_e_kb, l3_kb, line_b = 48, 32, 64, 3072, 4096, 20480, 64
    isa: list[str] = []

    if os.name == "nt":
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            blen_c = wt.DWORD(0)
            k32.GetLogicalProcessorInformationEx(0, None, ctypes.byref(blen_c))
            if blen_c.value:
                buf_c = (ctypes.c_ubyte * blen_c.value)()
                if k32.GetLogicalProcessorInformationEx(0, buf_c, ctypes.byref(blen_c)):
                    cores_info: list[tuple[int, int]] = []
                    off = 0
                    while off + 36 <= blen_c.value:
                        sz = ctypes.c_uint32.from_buffer(buf_c, off + 4).value
                        if sz < 36:
                            break
                        cores_info.append((
                            ctypes.c_ubyte.from_buffer(buf_c, off + 9).value,
                            ctypes.c_size_t.from_buffer(buf_c, off + 32).value,
                        ))
                        off += sz
                    max_eff = max((e for e, _ in cores_info), default=0)
                    p_list = [m for e, m in cores_info if e == max_eff] if cores_info else []
                    e_list = [m for e, m in cores_info if e < max_eff] if cores_info else []
                    if p_list:
                        pcores = len(p_list)
                        ecores = len(e_list)
                        total_cores = pcores + ecores
                        all_comb = 0
                        for _, cm in cores_info:
                            all_comb |= cm
                        if all_comb:
                            all_mask = hex(all_comb)
                    elif detected_p > 0:
                        pcores = detected_p
                        ecores = max(0, total_cores - pcores)

            p_comb = int(pcore_mask, 16) if pcore_mask else ((1 << pcores) - 1)
            blen_k = wt.DWORD(0)
            k32.GetLogicalProcessorInformationEx(2, None, ctypes.byref(blen_k))
            if blen_k.value:
                buf_k = (ctypes.c_ubyte * blen_k.value)()
                if k32.GetLogicalProcessorInformationEx(2, buf_k, ctypes.byref(blen_k)):
                    l1d_p, l1d_e, l1i_s, l2_p, l2_e, l3_max = [], [], [], [], [], 0
                    off = 0
                    while off + 48 <= blen_k.value:
                        sz = ctypes.c_uint32.from_buffer(buf_k, off + 4).value
                        if sz < 48:
                            break
                        lvl = ctypes.c_ubyte.from_buffer(buf_k, off + 8).value
                        lsz = ctypes.c_uint16.from_buffer(buf_k, off + 10).value
                        csz_kb = int(ctypes.c_uint32.from_buffer(buf_k, off + 12).value // 1024)
                        ctype = ctypes.c_uint32.from_buffer(buf_k, off + 16).value
                        cmask = ctypes.c_size_t.from_buffer(buf_k, off + 40).value
                        if lsz > 0:
                            line_b = lsz
                        es_p = bool(cmask & p_comb) and not (cmask & ~p_comb)
                        if lvl == 1 and ctype == 2 and csz_kb > 0:
                            (l1d_p if es_p else l1d_e).append(csz_kb)
                        elif lvl == 1 and ctype == 1 and csz_kb > 0:
                            l1i_s.append(csz_kb)
                        elif lvl == 2 and ctype == 0 and csz_kb > 0:
                            (l2_p if es_p else l2_e).append(csz_kb)
                        elif lvl == 3 and ctype == 0 and csz_kb > l3_max:
                            l3_max = csz_kb
                        off += sz
                    if l1d_p:
                        l1d_p_kb = max(l1d_p)
                    if l1d_e:
                        l1d_e_kb = min(l1d_e)
                    if l1i_s:
                        l1i_kb = max(l1i_s)
                    if l2_p:
                        l2_p_kb = max(l2_p)
                    if l2_e:
                        l2_e_kb = max(l2_e)
                    if l3_max > 0:
                        l3_kb = l3_max

            k32.IsProcessorFeaturePresent.argtypes = [ctypes.c_uint32]
            k32.IsProcessorFeaturePresent.restype = ctypes.c_bool
            for code, nombre in (
                (10, "SSE2"), (13, "SSE3"), (36, "SSSE3"), (37, "SSE4.1"),
                (38, "SSE4.2"), (39, "AVX"), (40, "AVX2"), (41, "AVX-512F"), (45, "AVX-VNNI"),
            ):
                if k32.IsProcessorFeaturePresent(code):
                    isa.append(nombre)
        except Exception:  # noqa: BLE001
            pass

    if not isa:
        isa = ["SSE2", "AVX", "AVX2"]
    if "AVX2" in isa and "FMA3" not in isa:
        isa.append("FMA3")
    raiz = Path(__file__).resolve().parents[3]
    alder_dll = any((raiz / "Motores de Inferencia" / "llama.cpp").glob("*/ggml-cpu-alderlake.dll"))
    if "AVX2" in isa and "AVX-VNNI" not in isa and (ecores > 0 or alder_dll):
        isa.append("AVX-VNNI")

    return {
        "pcores": pcores,
        "ecores": ecores,
        "total_cores": total_cores,
        "pcore_mask": pcore_mask,
        "all_mask": all_mask,
        "l1d_pcore_kb": l1d_p_kb,
        "l1d_ecore_kb": l1d_e_kb,
        "l1i_kb": l1i_kb,
        "l2_pcore_kb": l2_p_kb,
        "l2_ecore_kb": l2_e_kb,
        "l3_kb": l3_kb,
        "cache_line_bytes": line_b,
        "isa": isa,
        "ggml_cpu_alderlake": alder_dll,
    }


def configurar_cpu_ia_entorno(
    env: dict[str, str] | None = None,
    *,
    pcores: int | None = None,
    overwrite: bool = False,
) -> dict[str, str]:
    """Configura ISA (AVX2/AVX-VNNI), cachés JIT (L1I/oneDNN) e hilos P-Core en procesos IA."""
    perfil = perfil_cpu_hardware()
    p = max(1, int(pcores or perfil["pcores"]))
    isa = set(perfil.get("isa") or ())
    if "AVX-512F" in isa:
        isa_onednn = "AVX512_CORE_VNNI"
        mkl_isa = "AVX512"
    elif "AVX-VNNI" in isa:
        isa_onednn = "AVX2_VNNI"
        mkl_isa = "AVX2"
    else:
        isa_onednn = "AVX2"
        mkl_isa = "AVX2"

    vars_cpu = {
        "ONEDNN_MAX_CPU_ISA": isa_onednn,
        "DNNL_MAX_CPU_ISA": isa_onednn,
        "MKL_ENABLE_INSTRUCTIONS": mkl_isa,
        "ONEDNN_PRIMITIVE_CACHE_CAPACITY": "2048",
        "OMP_NUM_THREADS": str(p),
        "MKL_NUM_THREADS": str(p),
        "OPENBLAS_NUM_THREADS": str(p),
        "VECLIB_MAXIMUM_THREADS": str(p),
        "NUMEXPR_NUM_THREADS": str(p),
        "OMP_WAIT_POLICY": "ACTIVE",
        "KMP_BLOCKTIME": "1",
        "OMP_PROC_BIND": "close",
        "OMP_PLACES": "cores",
        "OV_CPU_SCHEDULING_CORE_TYPE": "PCORE_ONLY",
        "OV_CPU_INFERENCE_NUM_THREADS": str(p),
        "OV_CPU_ENABLE_CPU_PINNING": "YES",
        "MATICK_CPU_PCORES": str(p),
        "MATICK_CPU_ISA_OPT": "1",
    }
    destino = os.environ if env is None else env
    for k, v in vars_cpu.items():
        if overwrite:
            destino[k] = v
        else:
            destino.setdefault(k, v)
    return vars_cpu


def configurar_cache_dram_nvme(raiz: Path | str, env: dict[str, str] | None = None) -> dict[str, str]:
    """Configura rutas persistentes en el NVMe local (v2.0) para cachés CUDA, llama.cpp, OpenVINO, HF y PyTorch."""
    base = Path(raiz).expanduser().resolve()
    cache_root = base / "datos" / "cache"
    subcarpetas = {
        "llama": cache_root / "llama",
        "slots": cache_root / "llama" / "slots",
        "cuda": cache_root / "cuda",
        "openvino": cache_root / "openvino",
        "hf": cache_root / "hf",
        "torch": cache_root / "torch",
    }
    base_key = str(base).casefold()
    if base_key not in _CACHE_CONFIGURADO_RAICES:
        for carp in subcarpetas.values():
            try:
                carp.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
        _CACHE_CONFIGURADO_RAICES.add(base_key)
    else:
        for carp in (subcarpetas["slots"], subcarpetas["cuda"]):
            try:
                carp.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass

    vars_cache = {
        "CUDA_CACHE_DISABLE": "0",
        "CUDA_CACHE_PATH": str(subcarpetas["cuda"]),
        "CUDA_CACHE_MAXSIZE": "2147483648",
        "LLAMA_CACHE": str(subcarpetas["llama"]),
        "OV_CACHE_DIR": str(subcarpetas["openvino"]),
        "HF_HOME": str(subcarpetas["hf"]),
        "HF_HUB_CACHE": str(subcarpetas["hf"] / "hub"),
        "TORCHINDUCTOR_CACHE_DIR": str(subcarpetas["torch"]),
        "MATICK_DRAM_NVME_CACHE": "1",
    }
    destino = os.environ if env is None else env
    for k, v in vars_cache.items():
        destino[k] = v
    vars_cpu = configurar_cpu_ia_entorno(destino)
    return {**vars_cache, **vars_cpu}


def info_almacenamiento_y_dram(raiz: Path | str) -> dict[str, Any]:
    """Devuelve resumen real del presupuesto DRAM y rutas de caché en NVMe."""
    tot_mib, avail_mib = dram_estado_mib()
    vars_cache = configurar_cache_dram_nvme(raiz, env={})
    return {
        "dram_total_mib": tot_mib,
        "dram_disponible_mib": avail_mib,
        "llama_cache_ram_mib": cache_ram_llama_mib(es_embedding=False),
        "embedding_cache_ram_mib": cache_ram_llama_mib(es_embedding=True),
        "sqlite_mmap_bytes": 536_870_912 if tot_mib >= 16384 else 134_217_728,
        "sqlite_cache_kib": 65_536 if tot_mib >= 16384 else 32_768,
        "cache_dirs": vars_cache,
        "cpu": perfil_cpu_hardware(),
    }


def optimizar_sqlite_dram(
    con: sqlite3.Connection,
    *,
    mmap_bytes: int = 536_870_912,
    cache_kib: int = 65_536,
    wal: bool = True,
) -> sqlite3.Connection:
    """Activa WAL, mapeo en DRAM (mmap_size) y caché de páginas en RAM sobre el NVMe."""
    pragmas: list[str] = []
    if wal:
        pragmas.append("PRAGMA journal_mode=WAL")
    pragmas.extend([
        "PRAGMA synchronous=NORMAL",
        "PRAGMA temp_store=MEMORY",
        f"PRAGMA cache_size=-{max(2048, int(cache_kib))}",
        f"PRAGMA mmap_size={max(0, int(mmap_bytes))}",
        "PRAGMA busy_timeout=15000",
    ])
    for sql in pragmas:
        try:
            con.execute(sql)
        except sqlite3.Error:
            pass
    return con


def _limite_precalentamiento_dram() -> int:
    """Presupuesto máximo de precalentamiento por archivo según DRAM disponible (hasta 6 GiB en 32 GB)."""
    _, avail_mib = dram_estado_mib()
    if avail_mib >= 16384:
        return 6 * 1024 * 1024 * 1024
    if avail_mib >= 12288:
        return 4_294_967_296
    return max(268_435_456, min(2_147_483_648, (avail_mib // 4) * 1024 * 1024))


def _leer_franja_dram(ruta: Path, inicio: int, fin: int, paso: int) -> int:
    total = 0
    try:
        with ruta.open("rb", buffering=0) as fh:
            fh.seek(inicio)
            pos = inicio
            while pos < fin:
                bloque = fh.read(min(paso, fin - pos))
                if not bloque:
                    break
                n = len(bloque)
                total += n
                pos += n
    except OSError:
        pass
    return total


def _leer_hacia_dram(ruta: Path, max_bytes: int, chunk_bytes: int) -> None:
    try:
        if not ruta.is_file():
            return
        st = ruta.stat()
        clave = (str(ruta).casefold(), int(st.st_mtime_ns))
        ahora = time.monotonic()
        with _PRECALENTADO_LOCK:
            ultimo = _PRECALENTADO.get(clave, 0.0)
            if ultimo and ahora - ultimo < 300.0:
                return
            _PRECALENTADO[clave] = ahora
            if len(_PRECALENTADO) > 256:
                antiguos = sorted(_PRECALENTADO.items(), key=lambda kv: kv[1])[:64]
                for k_old, _ in antiguos:
                    _PRECALENTADO.pop(k_old, None)
        tam = int(st.st_size)
        if tam <= 0:
            return
        limite = max(0, int(max_bytes))
        objetivo = tam if limite == 0 else min(tam, limite)
        paso = max(65536, int(chunk_bytes))
        if objetivo >= 64 * 1024 * 1024:
            hilos = 16 if objetivo >= 512 * 1024 * 1024 else 8
            franja = (objetivo + hilos - 1) // hilos
            rangos = [(i * franja, min(objetivo, (i + 1) * franja)) for i in range(hilos) if i * franja < objetivo]
            with ThreadPoolExecutor(max_workers=len(rangos)) as pool:
                list(pool.map(lambda r: _leer_franja_dram(ruta, r[0], r[1], paso), rangos))
        else:
            _leer_franja_dram(ruta, 0, objetivo, paso)
    except OSError:
        pass


def precalentar_archivo_dram(
    ruta: Path | str,
    *,
    max_bytes: int | None = None,
    chunk_bytes: int = 8 * 1024 * 1024,
    async_bg: bool = True,
) -> bool:
    """Lee en paralelo (8 colas NVMe) un archivo hacia el System File Cache en DRAM."""
    if not ruta:
        return False
    p = Path(ruta)
    if not p.is_file():
        return False
    limite = _limite_precalentamiento_dram() if max_bytes is None else int(max_bytes)
    if async_bg:
        threading.Thread(
            target=_leer_hacia_dram,
            args=(p, limite, chunk_bytes),
            name="MatickDramWarm",
            daemon=True,
        ).start()
        return True
    _leer_hacia_dram(p, limite, chunk_bytes)
    return True


def medir_velocidad_nvme_dram(raiz: Path | str, tamano_mb: int = 256, hilos: int = 8) -> dict[str, Any]:
    """Mide velocidad real de escritura y lectura paralela multi-cola sobre NVMe + caché DRAM."""
    base = Path(raiz).expanduser().resolve()
    temp_dir = base / "datos" / "temporales"
    temp_dir.mkdir(parents=True, exist_ok=True)
    archivo = temp_dir / f"bench-nvme-dram-{os.getpid()}-{int(time.time() * 1000)}.tmp"
    mb = max(32, min(int(tamano_mb or 256), 1024))
    n_hilos = max(1, min(int(hilos or 8), 16))
    total_bytes = mb * 1024 * 1024
    bloque_sz = 8 * 1024 * 1024
    patron = (b"MATICK_NVME_DRAM_X570H_" * (bloque_sz // 24 + 1))[:bloque_sz]
    franja = (total_bytes + n_hilos - 1) // n_hilos
    rangos = [(i * franja, min(total_bytes, (i + 1) * franja)) for i in range(n_hilos) if i * franja < total_bytes]

    def _escribir_rango(r: tuple[int, int]) -> int:
        ini, fin = r
        escrito = 0
        with archivo.open("r+b", buffering=0) as fh:
            fh.seek(ini)
            pos = ini
            while pos < fin:
                n = min(bloque_sz, fin - pos)
                fh.write(patron if n == bloque_sz else patron[:n])
                pos += n
                escrito += n
        return escrito

    try:
        with archivo.open("wb") as fh:
            fh.truncate(total_bytes)
        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=len(rangos)) as pool:
            escritos = sum(pool.map(_escribir_rango, rangos))
        dt_w = max(0.0005, time.perf_counter() - t0)

        t1 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=len(rangos)) as pool:
            leidos = sum(pool.map(lambda r: _leer_franja_dram(archivo, r[0], r[1], bloque_sz), rangos))
        dt_r = max(0.0005, time.perf_counter() - t1)

        return {
            "tamano_mb": round(total_bytes / (1024 * 1024), 1),
            "hilos": len(rangos),
            "escritura_mb_s": round((escritos / (1024 * 1024)) / dt_w, 1),
            "lectura_mb_s": round((leidos / (1024 * 1024)) / dt_r, 1),
            "escritura_s": round(dt_w, 4),
            "lectura_s": round(dt_r, 4),
        }
    finally:
        try:
            archivo.unlink(missing_ok=True)
        except OSError:
            pass


def _leer_directo_windows_rango(ruta_str: str, inicio: int, fin: int, bloque_sz: int) -> int:
    """Lee un rango alineado a 4 KiB con FILE_FLAG_NO_BUFFERING directo desde el controlador NVMe."""
    if os.name != "nt":
        return _leer_franja_dram(Path(ruta_str), inicio, fin, bloque_sz)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    GENERIC_READ = 0x80000000
    FILE_SHARE_READ = 0x00000001
    FILE_SHARE_WRITE = 0x00000002
    OPEN_EXISTING = 3
    FILE_FLAG_NO_BUFFERING = 0x20000000
    FILE_FLAG_SEQUENTIAL_SCAN = 0x08000000
    INVALID_HANDLE_VALUE = wt.HANDLE(-1).value

    k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
    k32.CreateFileW.restype = wt.HANDLE
    k32.SetFilePointerEx.argtypes = [wt.HANDLE, ctypes.c_int64, ctypes.POINTER(ctypes.c_int64), wt.DWORD]
    k32.SetFilePointerEx.restype = wt.BOOL
    k32.ReadFile.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
    k32.ReadFile.restype = wt.BOOL
    k32.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wt.DWORD, wt.DWORD]
    k32.VirtualAlloc.restype = ctypes.c_void_p
    k32.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wt.DWORD]
    k32.VirtualFree.restype = wt.BOOL
    k32.CloseHandle.argtypes = [wt.HANDLE]
    k32.CloseHandle.restype = wt.BOOL

    h = k32.CreateFileW(
        ruta_str, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, None,
        OPEN_EXISTING, FILE_FLAG_NO_BUFFERING | FILE_FLAG_SEQUENTIAL_SCAN, None,
    )
    if h == INVALID_HANDLE_VALUE or not h:
        return 0
    buf = k32.VirtualAlloc(None, bloque_sz, 0x3000, 0x04)  # MEM_COMMIT|MEM_RESERVE, PAGE_READWRITE
    if not buf:
        k32.CloseHandle(h)
        return 0
    total = 0
    try:
        nuevo_pos = ctypes.c_int64(0)
        k32.SetFilePointerEx(h, ctypes.c_int64(inicio), ctypes.byref(nuevo_pos), 0)
        pos = inicio
        leido = wt.DWORD(0)
        while pos < fin:
            pedir = min(bloque_sz, fin - pos)
            # Alinear hacia abajo a múltiplo de 4096 bytes para NO_BUFFERING
            pedir_al = (pedir // 4096) * 4096
            if pedir_al <= 0:
                break
            if not k32.ReadFile(h, buf, pedir_al, ctypes.byref(leido), None) or leido.value == 0:
                break
            total += int(leido.value)
            pos += int(leido.value)
    finally:
        k32.VirtualFree(buf, 0, 0x8000)
        k32.CloseHandle(h)
    return total


def medir_velocidad_nvme_directo(raiz: Path | str, tamano_mb: int = 256, hilos: int = 8) -> dict[str, Any]:
    """Mide velocidad real de NVMe sin caché OS (Direct I/O) + lectura/escritura DRAM paralela."""
    base = Path(raiz).expanduser().resolve()
    temp_dir = base / "datos" / "temporales"
    temp_dir.mkdir(parents=True, exist_ok=True)
    archivo = temp_dir / f"bench-nvme-dio-{os.getpid()}-{int(time.time() * 1000)}.tmp"
    mb = max(32, min(int(tamano_mb or 256), 1024))
    n_hilos = max(1, min(int(hilos or 8), 16))
    bloque_sz = 4 * 1024 * 1024
    # Múltiplo exacto de 4 MiB por hilo para cumplir alineación DirectIO de 4 KiB
    total_bytes = ((mb * 1024 * 1024) // (n_hilos * bloque_sz) or 1) * (n_hilos * bloque_sz)
    patron = (b"MATICK_NVME_PCIE5_X570H_" * (bloque_sz // 24 + 1))[:bloque_sz]
    franja = total_bytes // n_hilos
    rangos = [(i * franja, (i + 1) * franja) for i in range(n_hilos)]

    def _escribir_rango(r: tuple[int, int]) -> int:
        ini, fin = r
        escrito = 0
        with archivo.open("r+b", buffering=0) as fh:
            fh.seek(ini)
            pos = ini
            while pos < fin:
                n = min(bloque_sz, fin - pos)
                fh.write(patron if n == bloque_sz else patron[:n])
                pos += n
                escrito += n
        return escrito

    try:
        with archivo.open("wb") as fh:
            fh.truncate(total_bytes)
        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=len(rangos)) as pool:
            escritos = sum(pool.map(_escribir_rango, rangos))
        dt_w = max(0.0005, time.perf_counter() - t0)

        t1 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=len(rangos)) as pool:
            leidos_dram = sum(pool.map(lambda r: _leer_franja_dram(archivo, r[0], r[1], bloque_sz), rangos))
        dt_dram = max(0.0005, time.perf_counter() - t1)

        t2 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=len(rangos)) as pool:
            leidos_dio = sum(pool.map(lambda r: _leer_directo_windows_rango(str(archivo), r[0], r[1], bloque_sz), rangos))
        dt_dio = max(0.0005, time.perf_counter() - t2)

        return {
            "tamano_mb": round(total_bytes / (1024 * 1024), 1),
            "hilos": len(rangos),
            "unidad": str(base.drive or base),
            "escritura_mb_s": round((escritos / (1024 * 1024)) / dt_w, 1),
            "dram_cache_mb_s": round((leidos_dram / (1024 * 1024)) / dt_dram, 1),
            "nvme_directo_mb_s": round((leidos_dio / (1024 * 1024)) / dt_dio, 1),
            "lectura_mb_s": round((leidos_dio / (1024 * 1024)) / dt_dio, 1),
            "dio_s": round(dt_dio, 4),
        }
    finally:
        try:
            archivo.unlink(missing_ok=True)
        except OSError:
            pass


@lru_cache(maxsize=1)
def pcores_cpu_mask() -> tuple[str | None, int]:
    """Detecta los núcleos P-Core en Windows (EfficiencyClass > 0) para dejar libres los E-Cores."""
    total_cores = os.cpu_count() or 10
    fallback_threads = max(4, min(6, total_cores - 2))
    if os.name != "nt":
        return None, fallback_threads
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        buf_len = wt.DWORD(0)
        k32.GetLogicalProcessorInformationEx(0, None, ctypes.byref(buf_len))
        if not buf_len.value:
            return None, fallback_threads
        buf = (ctypes.c_ubyte * buf_len.value)()
        if not k32.GetLogicalProcessorInformationEx(0, buf, ctypes.byref(buf_len)):
            return None, fallback_threads
        cores: list[tuple[int, int]] = []
        off = 0
        while off + 36 <= buf_len.value:
            sz = ctypes.c_uint32.from_buffer(buf, off + 4).value
            if sz < 36:
                break
            eff = ctypes.c_ubyte.from_buffer(buf, off + 9).value
            mask = ctypes.c_size_t.from_buffer(buf, off + 32).value
            cores.append((eff, mask))
            off += sz
        max_eff = max((eff for eff, _ in cores), default=0)
        if max_eff <= 0:
            return None, fallback_threads
        pcore_masks = [mask for eff, mask in cores if eff == max_eff]
        ecore_present = any(eff < max_eff for eff, _ in cores)
        if not pcore_masks or not ecore_present:
            return None, min(len(cores) or fallback_threads, 6)
        combined = 0
        for m in pcore_masks:
            combined |= m
        return hex(combined), len(pcore_masks)
    except Exception:  # noqa: BLE001
        return None, fallback_threads


def _hilos_optimos(background_safe: bool = False) -> tuple[int, int]:
    perfil = perfil_cpu_hardware()
    pcores = max(2, int(perfil.get("pcores") or 6))
    totales = max(pcores, int(perfil.get("total_cores") or os.cpu_count() or 10))
    if background_safe:
        t = max(2, min(6, pcores))
        return t, t
    # En primer plano se habilitan todos los núcleos; el planificador de Windows conserva libertad.
    return totales, totales


def vram_libre_mib() -> tuple[int, int]:
    """Devuelve (total_mib, libre_mib) reales de NVIDIA vía nvidia-smi, o estimación segura."""
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.total,memory.free", "--format=csv,noheader,nounits"],
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
            creationflags=_SIN_VENTANA,
        )
        linea = next((l.strip() for l in out.splitlines() if l.strip()), "")
        partes = [int(float(x.strip())) for x in linea.split(",")[:2]]
        if len(partes) == 2 and partes[0] > 0:
            return partes[0], max(0, partes[1])
    except Exception:  # noqa: BLE001
        pass
    return DEFAULT_VRAM_TOTAL_MIB, DEFAULT_VRAM_TOTAL_MIB - 700


def tamano_modelo_y_mmproj(ruta_gguf: Path | str | None, fallback_bytes: int = 0) -> tuple[int, int]:
    """Devuelve (bytes_gguf, bytes_mmproj) buscando cualquier proyector hermano."""
    fb = max(0, int(fallback_bytes or 0))
    if not ruta_gguf:
        return fb, 0
    p = Path(ruta_gguf)
    try:
        gguf_b = p.stat().st_size if p.is_file() else fb
    except OSError:
        gguf_b = fb
    mmproj_b = 0
    if p.parent.is_dir():
        candidatos = [f for f in p.parent.glob("*mmproj*.gguf") if f.is_file()]
        if candidatos:
            try:
                mmproj_b = max(f.stat().st_size for f in candidatos)
            except OSError:
                mmproj_b = 0
    return gguf_b, mmproj_b


def perfil_optimo_llama(
    size_bytes: int,
    mmproj_bytes: int = 0,
    vram_total_mib: int | None = None,
) -> dict[str, Any]:
    """Calcula parámetros óptimos de carga según tamaño real del GGUF y la VRAM física."""
    total_mib = int(vram_total_mib or DEFAULT_VRAM_TOTAL_MIB)
    vram_gb = total_mib / 1024.0
    total_gb = (max(0, int(size_bytes)) + max(0, int(mmproj_bytes))) / float(1024 ** 3)
    threads, threads_batch = _hilos_optimos()

    base: dict[str, Any] = {
        "flash_attention": True,
        "cache_type_k": "q8_0",
        "cache_type_v": "q8_0",
        "offload_kv_cache_to_gpu": True,
        "mmproj_offload": True,
        "parallel": 1,
        "kv_unified_per_slot": 0,
        "mmap": True,
        "keep_model_in_memory": False,
        "threads": threads,
        "threads_batch": threads_batch,
        "cpu_mask": perfil_cpu_hardware().get("all_mask") or pcores_cpu_mask()[0],
        "cpu_mask_batch": perfil_cpu_hardware().get("all_mask"),
        "cpu_strict": False,
        "cpu_strict_batch": False,
        "poll": 50,
        "poll_batch": 1,
        "repack": True,
    }

    # Escala relativa a la VRAM real (en RTX 5060 ~8.0 GB)
    ratio = total_gb / max(4.0, vram_gb)

    if total_gb <= 2.2:
        # Modelos ultracompactos (ej. Qwen3-0.6B): 100 % en GPU con contexto sano
        base.update({
            "context_length": 16384,
            "gpu_layers": "all",
            "fit_gpu_memory": True,
            "eval_batch_size": 2048,
            "physical_batch_size": 1024,
        })
    elif ratio <= 0.56:
        # Modelos pequeños/medianos que caben íntegros en GPU + 32K KV Q8 (ej. Gemma 4 E2B v4 ~3.5 GB)
        base.update({
            "context_length": 32768,
            "gpu_layers": "all",
            "fit_gpu_memory": True,
            "eval_batch_size": 2048,
            "physical_batch_size": 1024,
        })
    elif ratio <= 0.78:
        # Modelos medianos apretados (ej. Gemma 4 E4B+mmproj, Qwen3.5-9B, Gemma 4 12B Q3, Coder-14B Q3)
        base.update({
            "context_length": 16384,
            "gpu_layers": "auto",
            "fit_gpu_memory": True,
            "eval_batch_size": 2048,
            "physical_batch_size": 512,
        })
    elif ratio <= 0.96:
        # Modelos al límite de 8 GB (ej. DeepSeek-R1-8B Q6 6.98 GB): recorta KV/ubatch para no derramar a RAM
        base.update({
            "context_length": 12288,
            "gpu_layers": "auto",
            "fit_gpu_memory": True,
            "eval_batch_size": 1024,
            "physical_batch_size": 512,
        })
    else:
        # Modelos MoE o grandes > VRAM (ej. Qwen3.6-35B-A3B, LFM2-24B):
        # KV q8_0 + ubatch 1024 + fit-target ajustado deja máxima atención y capas en GPU
        base.update({
            "context_length": 16384,
            "gpu_layers": "auto",
            "fit_gpu_memory": True,
            "eval_batch_size": 2048,
            "physical_batch_size": 1024,
        })

    return base


def es_perfil_legado_degradado(
    params: dict[str, Any] | None,
    *,
    size_bytes: int,
    vram_total_mib: int | None = None,
    architecture: str = "",
    has_dflash: bool = False,
) -> bool:
    """Detecta perfiles viejos guardados en BD que frenan los modelos grandes (> VRAM)."""
    if not isinstance(params, dict) or not params:
        return False
    total_mib = int(vram_total_mib or DEFAULT_VRAM_TOTAL_MIB)
    vram_gb = total_mib / 1024.0
    total_gb = max(0, int(size_bytes)) / float(1024 ** 3)
    if total_gb <= (vram_gb * 0.96) or total_gb > 28.0:
        return False
    arch_n = (architecture or "").strip().lower()
    es_moe = "moe" in arch_n or arch_n in {
        "glm-dsa", "glm5-next", "mistral-large4", "deepseek4",
        "deepseek41", "kimi-k3", "mimo2", "olmoe", "qwen4exp",
    }
    if has_dflash and not es_moe:
        if params.get("draft_gpu_layers") in (0, "0"):
            return True
        if "--no-repack" in str(params.get("llama_args_override") or ""):
            return True
        if not params.get("n_cpu_ffn") and params.get("gpu_layers") == "auto" and params.get("fit_gpu_memory") is True:
            return True
        return False
    if es_moe:
        if params.get("gpu_layers") == "auto" and params.get("fit_gpu_memory") is True:
            pcores = max(2, int(perfil_cpu_hardware().get("pcores") or 6))
            th = params.get("threads")
            if not params.get("cpu_moe") or params.get("speculative_type") == "draft-mtp":
                return True
            if th is not None and int(th) != pcores:
                return True
        return False
    return False


def perfil_optimo_matick_cpp(
    size_bytes: int,
    mmproj_bytes: int = 0,
    vram_total_mib: int | None = None,
    *,
    architecture: str = "",
    block_count: int = 0,
    dflash_model_id: str = "",
) -> dict[str, Any]:
    """Perfil avanzado de Matick.cpp para modelos medianos, MoE 24B-35B+, 30B densos y hasta 744B."""
    out = perfil_optimo_llama(size_bytes, mmproj_bytes, vram_total_mib=vram_total_mib)
    total_mib = int(vram_total_mib or DEFAULT_VRAM_TOTAL_MIB)
    vram_gb = total_mib / 1024.0
    total_gb = (max(0, int(size_bytes)) + max(0, int(mmproj_bytes))) / float(1024 ** 3)
    arch_n = (architecture or "").strip().lower()
    es_moe = "moe" in arch_n or arch_n in {"glm-dsa", "glm5-next", "mistral-large4", "deepseek4", "deepseek41", "kimi-k3", "mimo2", "olmoe", "qwen4exp"}

    out.setdefault("matick_backend", "auto")
    out.setdefault("nvme_layout_mode", "link")

    if total_gb > 28.0:
        # Modelos de 30 GB a 744B: streaming desde NVMe sin bloquear DRAM.
        out["keep_model_in_memory"] = False
        out["mmap"] = True
        out["load_mode"] = "mmap"
        out["lazy_mode"] = "on"
        out["context_length"] = min(int(out.get("context_length") or 16384), 16384)
        return out

    if total_gb > (vram_gb * 0.96):
        cpu_hw = perfil_cpu_hardware()
        pcores = max(2, int(cpu_hw.get("pcores") or 6))
        totales = max(pcores, int(cpu_hw.get("total_cores") or os.cpu_count() or 10))
        pcore_mask = cpu_hw.get("pcore_mask") or "0x3f"
        all_mask = cpu_hw.get("all_mask") or "0x3ff"
        out["keep_model_in_memory"] = False
        out["mmap"] = True
        out["load_mode"] = "mmap"
        out["lazy_mode"] = "auto"
        out["cache_type_k"] = "q8_0"
        out["cache_type_v"] = "q8_0"
        out["flash_attention"] = True
        out["gpu_layers"] = "all"
        out["fit_gpu_memory"] = False
        out["repack"] = True
        out["background_safe"] = False
        out["process_priority"] = "auto"
        out["llama_args_override"] = "[]"
        if total_gb > 12.0:
            out["mmproj_offload"] = False
        if es_moe:
            # Medido en RTX 5060 + Core Ultra 5 225F (DDR5-6000): expertos MoE en RAM con 6 P-Cores
            # y atención/embeddings/KV en GPU alcanza ~22.6 tok/s sin copiar por PCIe ni saturar 8 GB.
            out["cpu_moe"] = True
            out["threads"] = pcores
            out["cpu_mask"] = pcore_mask
            out["threads_batch"] = totales
            out["cpu_mask_batch"] = all_mask
            out["speculative_type"] = "none"
            out["speculative_model"] = ""
        else:
            # Modelos densos 24B-30B (ej. Muse Glimmer 30B): atención + DFlash n=16 en VRAM + FFN en RAM
            out["mmproj_offload"] = False
            out["threads"] = totales
            out["threads_batch"] = totales
            out["cpu_mask"] = all_mask
            out["cpu_mask_batch"] = all_mask
            if block_count and block_count > 20:
                margen_gpu = 4 if (total_mib <= 9000 and dflash_model_id) else 8
                out["n_cpu_ffn"] = max(12, block_count - margen_gpu)
            if dflash_model_id:
                out["context_length"] = min(int(out.get("context_length") or 8192), 8192)
                out["speculative_type"] = "draft-dflash"
                out["speculative_model"] = dflash_model_id
                out["speculative_tokens"] = 16
                out["draft_gpu_layers"] = "all"
                out["draft_cache_type_k"] = "q8_0"
                out["draft_cache_type_v"] = "q8_0"
    return out


def perfil_muse_glimmer_fluido(
    draft_model_id: str | None = None,
    gpu_layers: int | str = "all",
    context_length: int = 8192,
    mmproj_offload: bool = False,
    draft_gpu_layers: int | str = "all",
    fit_gpu_memory: bool = False,
    fit_target_mib: int = FIT_TARGET_MIB_FLUIDO,
) -> dict[str, dict[str, Any]]:
    """Perfil Modo Fluido (Background Safe) para Muse Glimmer 30B en hardware RTX 5060 / 32 GB RAM / 225F."""
    mask, pcores = pcores_cpu_mask()
    threads = max(2, min(6, pcores))
    load: dict[str, Any] = {
        "background_safe": True,
        "process_priority": "below_normal",
        "context_length": context_length,
        "gpu_layers": gpu_layers,
        "n_cpu_ffn": 50,
        "fit_gpu_memory": fit_gpu_memory,
        "fit_target_mib": fit_target_mib,
        "eval_batch_size": 1024,
        "physical_batch_size": 512,
        "threads": threads,
        "threads_batch": threads,
        "parallel": 1,
        "kv_unified_per_slot": 0,
        "ctx_checkpoints": 32,
        "reasoning_budget": -1,
        "cache_type_k": "q8_0",
        "cache_type_v": "q8_0",
        "flash_attention": True,
        "offload_kv_cache_to_gpu": True,
        "mmproj_offload": mmproj_offload,
        "context_shift": False,
        "prompt_cache": True,
        "keep_model_in_memory": False,
        "mmap": True,
        "load_mode": "mmap",
        "lazy_mode": "auto",
        "split_mode": "layer",
        "main_gpu": 0,
        "poll": 20,
        "repack": True,
        "llama_args_override": "[]",
    }
    if mask:
        load["cpu_mask"] = mask
    if draft_model_id:
        load.update({
            "speculative_type": "draft-dflash",
            "speculative_model": draft_model_id,
            "speculative_tokens": 16,
            "draft_gpu_layers": draft_gpu_layers,
            "draft_cache_type_k": "q8_0",
            "draft_cache_type_v": "q8_0",
        })
    generation: dict[str, Any] = {
        "temperature": 1.0,
        "top_p": 0.95,
        "top_k": 64,
        "min_p": 0.0,
        "repeat_penalty": 1.0,
        "presence_penalty": 0.0,
        "frequency_penalty": 0.0,
        "repeat_last_n": 64,
        "max_output_tokens": -1,
        "reasoning": "medium",
        "reasoning_format": "auto",
        "chat_template_kwargs": '{"reasoning_strength": "medium"}',
        "system_prompt": "Reasoning strength: medium",
    }
    return {"load": load, "generation": generation}


def sanear_parametros_carga(
    params: dict[str, Any] | None,
    size_bytes: int,
    mmproj_bytes: int = 0,
    vram_total_mib: int | None = None,
) -> dict[str, Any]:
    """Completa faltantes y corrige parámetros dañinos (p. ej. ctx 98K–131K o KV FP16) sin romper ajustes sanos."""
    fluido = bool((params or {}).get("background_safe"))
    opt = perfil_optimo_llama(size_bytes, mmproj_bytes, vram_total_mib=vram_total_mib)
    if fluido:
        t_fluido, tb_fluido = _hilos_optimos(background_safe=True)
        opt["threads"] = t_fluido
        opt["threads_batch"] = tb_fluido
    out = dict(params or {})

    # Rellenar claves críticas faltantes con el óptimo por tamaño
    for k, v in opt.items():
        if k not in out or out[k] is None or out[k] == "":
            out[k] = v

    # llama-server diferencia --poll (0..100) de --poll-batch (bandera 0/1).
    # Convierte también perfiles viejos que guardaron poll_batch=100.
    try:
        out["poll"] = max(0, min(100, int(out.get("poll", opt["poll"]))))
    except (TypeError, ValueError):
        out["poll"] = int(opt["poll"])
    try:
        out["poll_batch"] = 1 if int(out.get("poll_batch", opt["poll_batch"])) > 0 else 0
    except (TypeError, ValueError):
        out["poll_batch"] = int(opt["poll_batch"])

    cpu_mask, _pcores = pcores_cpu_mask()
    cpu_info = perfil_cpu_hardware()
    all_mask = cpu_info.get("all_mask")
    if cpu_mask and str(out.get("cpu_mask") or "").strip().lower() in {"", "0", "0x0"}:
        out["cpu_mask"] = cpu_mask
    if all_mask and str(out.get("cpu_mask_batch") or "").strip().lower() in {"", "0", "0x0"}:
        out["cpu_mask_batch"] = all_mask

    total_mib = int(vram_total_mib or DEFAULT_VRAM_TOTAL_MIB)
    total_gb = (max(0, int(size_bytes)) + max(0, int(mmproj_bytes))) / float(1024 ** 3)

    # Tope de contexto para impedir explosiones KV Cache -> RAM del sistema (vimos 98K–131K guardados en 8 GB!)
    if total_mib <= 9000 and out.get("contexto_completo") is True:
        # Perfil medido para este modelo: se respeta su contexto (hasta 131 072) en vez del tope genérico de 8 GB.
        out["context_length"] = max(4096, min(131072, int(out.get("context_length") or 131072)))
    elif total_mib <= 9000:
        max_ctx_seguro = 32768 if total_gb <= 4.3 else 16384
        if not fluido and total_gb >= 6.7 and total_gb <= 8.0:
            max_ctx_seguro = 12288
        ctx_actual = int(out.get("context_length") or opt["context_length"])
        if ctx_actual > max_ctx_seguro:
            out["context_length"] = max_ctx_seguro
        if ctx_actual < 2048:
            out["context_length"] = 4096

    # En GPU de 8 GB nunca dejar caché KV sin cuantizar ni batch diminuto que infrautiliza CUDA
    if total_mib <= 9000:
        if out.get("cache_type_k") in (None, "", "f16", "bf16", "f32"):
            out["cache_type_k"] = "q8_0"
        if out.get("cache_type_v") in (None, "", "f16", "bf16", "f32"):
            out["cache_type_v"] = "q8_0"

    out["flash_attention"] = True if out.get("flash_attention") is None else bool(out["flash_attention"])
    if out.get("load_mode") == "none" and fluido:
        out["mmap"] = False
    else:
        out["mmap"] = True
    out["keep_model_in_memory"] = False  # nunca clavar GGUFs de >4 GB bloqueando RAM si cambia de modelo
    out["parallel"] = 1
    out["offload_kv_cache_to_gpu"] = True

    if int(out.get("eval_batch_size") or 0) < 1024:
        out["eval_batch_size"] = opt["eval_batch_size"]
    if total_gb > 5.5 and int(out.get("physical_batch_size") or 0) > 1024:
        out["physical_batch_size"] = opt["physical_batch_size"]

    # Respetar capas GPU numéricas explícitas (p. ej. 12–14 capas en Modo Fluido) y topes explícitos.
    gl = out.get("gpu_layers")
    gl_explicito = isinstance(gl, int) or (isinstance(gl, str) and gl.isdecimal())
    if not gl_explicito:
        if total_gb <= 4.3 and total_mib >= 7500:
            out["gpu_layers"] = "all"
        elif total_gb > 4.5:
            out["gpu_layers"] = "auto"

    if fluido:
        out["process_priority"] = out.get("process_priority") or "below_normal"
        mask, pcores = pcores_cpu_mask()
        if mask:
            out["cpu_mask"] = mask
            out["cpu_mask_batch"] = mask  # Modo Fluido mantiene el trabajo en P-Cores.
            out["cpu_strict"] = True
            out["cpu_strict_batch"] = True
        max_hilos = max(2, min(6, pcores))
        out["threads"] = max(1, min(int(out.get("threads") or max_hilos), max_hilos))
        out["threads_batch"] = max(1, min(int(out.get("threads_batch") or max_hilos), max_hilos))
        if out.get("fit_gpu_memory") is True:
            out["fit_target_mib"] = max(1536, int(out.get("fit_target_mib") or FIT_TARGET_MIB_FLUIDO))
        elif out.get("fit_gpu_memory") is None:
            out["fit_gpu_memory"] = False if gl_explicito else True
            if out["fit_gpu_memory"]:
                out["fit_target_mib"] = max(1536, int(out.get("fit_target_mib") or FIT_TARGET_MIB_FLUIDO))
    else:
        if total_gb > 4.5 and out.get("fit_gpu_memory") is not False:
            out["fit_gpu_memory"] = True
        if not out.get("threads"):
            out["threads"] = opt["threads"]
        if not out.get("threads_batch"):
            out["threads_batch"] = opt["threads_batch"]
    return out
