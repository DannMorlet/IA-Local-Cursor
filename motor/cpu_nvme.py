r"""CPU Turbo INT8 + NVMe mmap zero-copy (Core Ultra 5 225F · 10 núcleos) para Tal en C:\IA\Matick.

Características:
- Sondeo hardware real del SSD NVMe vía Win32 IOCTL_STORAGE_QUERY_PROPERTY (modelo, bus, caché de escritura).
- Compilación OpenVINO CPU INT8 (AVX2/VNNI, todos los núcleos lógicos) con ráfagas de 32 tokens
  y cuantización simétrica per-channel INT8 sobre matrices densas (>= 65,536 pesos).
- Carga directa NVMe -> DRAM por `mmap` zero-copy de los archivos `.blob` precompilados (`import_model`),
  sin importar PyTorch ni reabrir `Tal.gguf` en arranques calientes.
- Caché persistente de contextos `BUKICT01` alineada a 64 bytes en NVMe (`motor\cache_buki`) con ventana
  de hasta 1,048,576 tokens (`1M ctx`): en HIT mapea únicamente páginas Top-K vía `mmap` sin recalcular.
"""
from __future__ import annotations

import ctypes
import hashlib
import io
import json
import math
import mmap
import os
import struct
import time
from pathlib import Path
from typing import Any

import numpy as np

from motor.red import CORTE_LOGIT
import openvino as ov

from motor.npu_turbo import (
    BATCH_B,
    BATCH_L,
    BOS,
    DECODE_K,
    EOS,
    HIDDEN_SIZE,
    NUM_LAYERS,
    PREFILL_L,
    decodificar_bytes_seguros_py,
)

ROOT_MATICK = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.environ.get("MATICK_DATA_DIR", str(ROOT_MATICK / "datos"))).resolve()
CACHE_NVME_DIR = DATA_DIR / "cache_buki"
CONTEXTO_MAX_CPU = 1_048_576
FORMATO_CACHE_CPU = 2

_BUKI_CTX_MAGIC = b"BUKICT01"
_BUKI_CTX_HDR = struct.Struct("<8sIIIIIQ16s16s")  # 64 bytes exactos
_ALIGN_64 = 64
_BUS_NAMES = {1: "SCSI", 3: "ATA", 7: "USB", 8: "RAID", 11: "SATA", 17: "NVMe"}


def _alinear(n: int, a: int = _ALIGN_64) -> int:
    return ((n + a - 1) // a) * a


def sondear_nvme_cpu(ruta: Path | str | None = None) -> dict[str, Any]:
    """Consulta directa Win32 IOCTL_STORAGE_QUERY_PROPERTY del SSD NVMe que respalda a Matick."""
    unidad = Path(ruta or ROOT_MATICK).resolve().drive or "C:"
    info: dict[str, Any] = {
        "disponible": False,
        "unidad": unidad,
        "modelo": "",
        "firmware": "",
        "bus_tipo": "Desconocido",
        "es_nvme": False,
        "cache_escritura_hardware": None,
        "mmap_zero_copy": True,
        "nota_dram": (
            "La DRAM física interna del controlador NVMe no es memoria direccionable directamente por la CPU; "
            "el Modo CPU la aprovecha al máximo vía mmap zero-copy (lecturas aleatorias asistidas por FTL), "
            "caché persistente de contextos 1M+ (BUKICT01) y precarga directa de .blob a DRAM."
        ),
    }
    if os.name != "nt":
        return info

    try:
        k32 = ctypes.windll.kernel32
        k32.CreateFileW.restype = ctypes.c_void_p
        k32.CreateFileW.argtypes = [
            ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
        ]
        k32.DeviceIoControl.argtypes = [
            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32,
            ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p,
        ]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]

        invalid = ctypes.c_void_p(-1).value
        h = k32.CreateFileW(f"\\\\.\\{unidad}", 0, 3, None, 3, 0, None)
        if not h or h == invalid:
            return info

        class _StoragePropertyQuery(ctypes.Structure):
            _fields_ = [
                ("PropertyId", ctypes.c_uint32),
                ("QueryType", ctypes.c_uint32),
                ("AdditionalParameters", ctypes.c_ubyte * 1),
            ]

        try:
            q = _StoragePropertyQuery(0, 0)
            buf = (ctypes.c_ubyte * 1024)()
            ret = ctypes.c_uint32(0)
            if k32.DeviceIoControl(h, 0x2D1400, ctypes.byref(q), ctypes.sizeof(q), buf, 1024, ctypes.byref(ret), None) and ret.value >= 36:
                raw = bytes(buf[: ret.value])
                vend_off, prod_off, rev_off, _ser_off, bus_type = struct.unpack_from("<IIIIB", raw, 12)

                def _cstr(off: int) -> str:
                    if off == 0 or off >= len(raw):
                        return ""
                    end = raw.find(b"\x00", off)
                    return raw[off : end if end != -1 else len(raw)].decode("ascii", "ignore").strip()

                vend = _cstr(vend_off)
                prod = _cstr(prod_off)
                info["disponible"] = True
                info["modelo"] = f"{vend} {prod}".strip() if vend and vend not in prod else prod
                info["firmware"] = _cstr(rev_off)
                info["bus_tipo"] = _BUS_NAMES.get(bus_type, f"Bus({bus_type})")
                info["es_nvme"] = bus_type == 17

            q_wc = _StoragePropertyQuery(4, 0)
            buf_wc = (ctypes.c_ubyte * 64)()
            ret_wc = ctypes.c_uint32(0)
            if k32.DeviceIoControl(h, 0x2D1400, ctypes.byref(q_wc), ctypes.sizeof(q_wc), buf_wc, 64, ctypes.byref(ret_wc), None) and ret_wc.value >= 24:
                _v, _sz, wc_type, wc_enabled = struct.unpack_from("<IIII", bytes(buf_wc[: ret_wc.value]), 0)
                info["cache_escritura_hardware"] = bool(wc_enabled == 1 or wc_type in (2, 3))
        finally:
            k32.CloseHandle(h)
    except Exception:
        pass
    return info


def _comprimir_pesos_int8(model: ov.Model) -> ov.Model:
    """Cuantiza matrices densas (>= 65,536 pesos) a INT8 simétrico por canal con escala FP16."""
    import openvino.opset13 as ops

    for op in list(model.get_ops()):
        if op.get_type_name() != "Constant":
            continue
        shape = list(op.get_output_shape(0))
        if len(shape) != 2 or shape[0] * shape[1] < 65536:
            continue
        if op.get_element_type() not in (ov.Type.f32, ov.Type.f16):
            continue
        if shape[0] == 258 and shape[1] == HIDDEN_SIZE:
            continue

        w = op.data.astype(np.float32)
        max_abs = np.max(np.abs(w), axis=1, keepdims=True)
        scale = np.maximum(max_abs / 127.0, 1e-8).astype(np.float16)
        q = np.clip(np.round(w / scale.astype(np.float32)), -127, 127).astype(np.int8)

        c_q = ops.constant(q, ov.Type.i8)
        c_s = ops.constant(scale, ov.Type.f16)
        deq = ops.convert(ops.multiply(ops.convert(c_q, ov.Type.f16), c_s), ov.Type.f32)
        for target_in in list(op.output(0).get_target_inputs()):
            target_in.replace_source_output(deq.output(0))

    model.validate_nodes_and_infer_types()
    return model


class CacheContextoNvmeCpu:
    """Caché persistente en NVMe (BUKICT01 · mmap zero-copy alineado a 64 B) para el Modo CPU."""

    def __init__(self, directorio: Path = CACHE_NVME_DIR, max_cache_mb: int = 2048) -> None:
        self.directorio = Path(directorio)
        self.directorio.mkdir(parents=True, exist_ok=True)
        self.max_cache_bytes = int(max_cache_mb) * 1048576
        self.hits = 0
        self.misses = 0

    @staticmethod
    def calcular_clave(raw: bytes | memoryview, hidden_size: int = HIDDEN_SIZE, num_layers: int = NUM_LAYERS, chunk_len: int = BATCH_L) -> bytes:
        h = hashlib.blake2b(digest_size=16)
        h.update(struct.pack("<IIIQ", hidden_size, num_layers, chunk_len, len(raw)))
        h.update(raw)
        return h.digest()

    def ruta_entrada(self, digest: bytes) -> Path:
        return self.directorio / f"{digest.hex()}.buki_ctx"

    def _limpiar_lru_si_excede(self) -> None:
        archivos = sorted(
            (p for p in self.directorio.glob("*.buki_ctx") if p.is_file()),
            key=lambda p: p.stat().st_mtime,
        )
        total = sum(p.stat().st_size for p in archivos)
        while total > self.max_cache_bytes and len(archivos) > 1:
            viejo = archivos.pop(0)
            try:
                sz = viejo.stat().st_size
                viejo.unlink(missing_ok=True)
                total -= sz
            except OSError:
                break

    def guardar_atomico(
        self,
        digest: bytes,
        mat_bloques_f32: np.ndarray,
        raw_bytes: bytes | memoryview,
        chunk_len: int = BATCH_L,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        mat_f16 = np.ascontiguousarray(mat_bloques_f32, dtype=np.float16)
        h_f16 = np.zeros((NUM_LAYERS, HIDDEN_SIZE), dtype=np.float16)
        n_bloques = int(mat_f16.shape[0])
        n_bytes_raw = len(raw_bytes)

        mat_u8 = mat_f16.view(np.uint8).reshape(-1)
        h_u8 = h_f16.view(np.uint8).reshape(-1)

        off_mat = _BUKI_CTX_HDR.size
        off_h = _alinear(off_mat + mat_u8.nbytes)
        off_raw = _alinear(off_h + h_u8.nbytes)
        pad_h = b"\x00" * (off_h - (off_mat + mat_u8.nbytes))
        pad_raw = b"\x00" * (off_raw - (off_h + h_u8.nbytes))

        hdr = _BUKI_CTX_HDR.pack(
            _BUKI_CTX_MAGIC, 1, HIDDEN_SIZE, NUM_LAYERS, int(chunk_len),
            n_bloques, n_bytes_raw, digest, b"\x00" * 16,
        )

        destino = self.ruta_entrada(digest)
        tmp = self.directorio / f".cpu.{digest.hex()}.{os.getpid()}.tmp"
        with tmp.open("wb") as f:
            f.write(hdr)
            f.write(mat_u8.tobytes())
            if pad_h:
                f.write(pad_h)
            f.write(h_u8.tobytes())
            if pad_raw:
                f.write(pad_raw)
            f.write(raw_bytes)
        os.replace(tmp, destino)
        self._limpiar_lru_si_excede()

        dt = max(1e-6, time.perf_counter() - t0)
        return {
            "ruta": str(destino),
            "bytes": destino.stat().st_size,
            "guardado_ms": round(dt * 1000.0, 2),
        }

    def consultar_mmap(self, digest: bytes, chunk_len: int = BATCH_L) -> dict[str, Any] | None:
        ruta = self.ruta_entrada(digest)
        if not ruta.is_file():
            self.misses += 1
            return None

        t0 = time.perf_counter()
        try:
            with ruta.open("rb") as f:
                with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                    if len(mm) < _BUKI_CTX_HDR.size:
                        self.misses += 1
                        return None
                    magic, ver, h_sz, n_lay, c_len, n_blk, n_raw, dig, _ = _BUKI_CTX_HDR.unpack_from(mm, 0)
                    if (
                        magic != _BUKI_CTX_MAGIC
                        or ver != 1
                        or h_sz != HIDDEN_SIZE
                        or n_lay != NUM_LAYERS
                        or c_len != chunk_len
                        or dig != digest
                    ):
                        self.misses += 1
                        return None

                    mat_nbytes = n_blk * h_sz * 2
                    h_nbytes = n_lay * h_sz * 2
                    off_mat = _BUKI_CTX_HDR.size
                    off_h = _alinear(off_mat + mat_nbytes)
                    off_raw = _alinear(off_h + h_nbytes)
                    if off_raw + n_raw > len(mm):
                        self.misses += 1
                        return None

                    mv = memoryview(mm)
                    try:
                        mat_f32 = np.frombuffer(mv[off_mat : off_mat + mat_nbytes], dtype=np.float16).reshape(n_blk, h_sz).astype(np.float32)
                    finally:
                        mv.release()
        except OSError:
            self.misses += 1
            return None

        try:
            os.utime(ruta, None)
        except OSError:
            pass

        self.hits += 1
        dt = max(1e-6, time.perf_counter() - t0)
        return {
            "ruta": ruta,
            "n_bloques": n_blk,
            "n_bytes_raw": n_raw,
            "chunk_len": c_len,
            "off_raw": off_raw,
            "mat_bloques": mat_f32,
            "nvme_mmap_ms": round(dt * 1000.0, 2),
        }

    @staticmethod
    def leer_fragmentos_mmap(
        ruta: Path,
        off_raw: int,
        n_bytes_raw: int,
        chunk_len: int,
        pares_score_idx: list[tuple[float, int]],
    ) -> list[dict[str, Any]]:
        """Lee únicamente las páginas Top-K directo desde NVMe usando mmap zero-copy."""
        fragmentos: list[dict[str, Any]] = []
        if not pares_score_idx:
            return fragmentos
        with ruta.open("rb") as f:
            with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                mv = memoryview(mm)
                try:
                    for sc, b_i in pares_score_idx:
                        s0 = b_i * chunk_len
                        if s0 >= n_bytes_raw:
                            continue
                        s1 = min(n_bytes_raw, s0 + chunk_len * 4)
                        frag = bytes(mv[off_raw + s0 : off_raw + s1]).decode("utf-8", errors="replace").strip()
                        if frag:
                            fragmentos.append({"bloque": int(b_i), "similitud": round(float(sc), 4), "texto": frag})
                finally:
                    mv.release()
        return fragmentos

    def estadisticas(self) -> dict[str, Any]:
        archivos = list(self.directorio.glob("*.buki_ctx")) if self.directorio.exists() else []
        bytes_tot = sum(p.stat().st_size for p in archivos if p.is_file())
        return {
            "directorio": str(self.directorio),
            "entradas": len(archivos),
            "mb_usados": round(bytes_tot / 1048576.0, 2),
            "hits": self.hits,
            "misses": self.misses,
        }


class MotorCpuNvme:
    """Motor OpenVINO CPU INT8 (10 núcleos) con carga mmap desde NVMe y caché 1M+ BUKICT01."""

    contexto_max_tokens = CONTEXTO_MAX_CPU

    def __init__(self, tal_path: str | Path, cache_dir: str | Path) -> None:
        t0 = time.perf_counter()
        self.tal_path = Path(tal_path)
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        if not self.tal_path.is_file():
            raise FileNotFoundError(f"Falta {self.tal_path}")

        self.nucleos = os.cpu_count() or 10
        self.nvme = sondear_nvme_cpu(self.tal_path)
        self.cache_nvme = CacheContextoNvmeCpu(CACHE_NVME_DIR)

        self.core = ov.Core()
        self._cfg_lat = {
            "PERFORMANCE_HINT": "LATENCY",
            "INFERENCE_NUM_THREADS": str(self.nucleos),
            "NUM_STREAMS": "1",
        }
        self._cfg_thr = {
            "PERFORMANCE_HINT": "THROUGHPUT",
            "INFERENCE_NUM_THREADS": str(self.nucleos),
        }

        modelo_nvme = str(self.nvme.get("modelo") or "").strip()
        if modelo_nvme:
            self.nombre_motor = f"CPU ({self.nucleos} núcleos · INT8 · NVMe {modelo_nvme})"
        else:
            self.nombre_motor = f"CPU ({self.nucleos} núcleos · INT8 · NVMe mmap)"

        self.parametros: int = 0
        self.sha256_tal: str = ""
        self.banco: list[dict[str, Any]] = []
        self.cargo_desde_blob: bool = False
        self.stats_carga_nvme: dict[str, Any] = {}

        self._req_pref = None
        self._req_dec = None
        self._req_batch = None
        self._blob_batch_path: Path | None = None

        if not self._intentar_carga_mmap_blobs():
            self._compilar_y_exportar_blobs()

        # Precalentamiento mínimo en CPU
        z = np.zeros((1, HIDDEN_SIZE), dtype=np.float32)
        toks0 = np.full((PREFILL_L,), BOS, dtype=np.int32)
        mask0 = np.zeros((PREFILL_L, 1), dtype=np.float32)
        mask0[0, 0] = 1.0
        self._req_pref.infer({"toks": toks0, "mask": mask0, "h0": z, "h1": z, "h2": z, "h3": z, "ruido": np.zeros((1, 258), dtype=np.float32)})
        self._req_dec.infer({"tok": np.array([BOS], dtype=np.int32), "h0": z, "h1": z, "h2": z, "h3": z, "ruido": np.zeros((DECODE_K, 258), dtype=np.float32)})

        self.carga_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    @staticmethod
    def _ruido(forma: tuple[int, int], temperatura: float) -> np.ndarray:
        """T·Gumbel en el host: argmax(logits + ruido) muestrea de softmax(logits/T); T=0 -> ceros (exacto)."""
        if temperatura <= 0:
            return np.zeros(forma, dtype=np.float32)
        u = np.clip(np.random.random(forma), 1e-9, 1.0 - 1e-9)
        return (-np.log(-np.log(u)) * float(temperatura)).astype(np.float32)

    def _meta_path(self) -> Path:
        return self.cache_dir / "tal_cpu_v3_meta.json"

    def _importar_blob_mmap(self, ruta_blob: Path, cfg: dict[str, str]) -> tuple[ov.CompiledModel, int]:
        with ruta_blob.open("rb") as f:
            with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                sz = len(mm)
                ten = ov.Tensor(np.frombuffer(mm, dtype=np.uint8))
                comp = self.core.import_model(ten, "CPU", cfg)
        return comp, sz

    def _intentar_carga_mmap_blobs(self) -> bool:
        meta_path = self._meta_path()
        if not meta_path.is_file():
            return False
        try:
            t_nv0 = time.perf_counter()
            meta = json.loads(meta_path.read_text("utf-8"))
            st = self.tal_path.stat()
            if (
                meta.get("version_formato") != FORMATO_CACHE_CPU
                or meta.get("tal_size") != st.st_size
                or meta.get("tal_mtime_ns") != st.st_mtime_ns
                or meta.get("ov_version") != ov.__version__
            ):
                return False

            blobs = meta.get("blobs") or {}
            p_pref = self.cache_dir / str(blobs.get("pref32") or "")
            p_dec = self.cache_dir / str(blobs.get("dec32") or "")
            p_batch = self.cache_dir / str(blobs.get("batch32x64") or "")
            if not (p_pref.is_file() and p_dec.is_file() and p_batch.is_file()):
                return False
            if min(p_pref.stat().st_size, p_dec.stat().st_size, p_batch.stat().st_size) <= 0:
                return False

            comp_pref, sz_pref = self._importar_blob_mmap(p_pref, self._cfg_lat)
            comp_dec, sz_dec = self._importar_blob_mmap(p_dec, self._cfg_lat)
            self._req_pref = comp_pref.create_infer_request()
            self._req_dec = comp_dec.create_infer_request()
            self._blob_batch_path = p_batch
            self._req_batch = None  # Carga lazy por mmap solo en MISS de contexto masivo

            dt = max(1e-6, time.perf_counter() - t_nv0)
            tot_bytes = sz_pref + sz_dec
            self.stats_carga_nvme = {
                "mb_leidos": round(tot_bytes / 1048576.0, 2),
                "carga_nvme_mmap_ms": round(dt * 1000.0, 2),
                "velocidad_mb_s": round((tot_bytes / 1048576.0) / dt, 1),
                "mmap_zero_copy": True,
                "desde_blob": True,
            }

            self.parametros = int(meta.get("parametros") or 0)
            self.sha256_tal = str(meta.get("sha256") or "")
            self.banco = list(meta.get("banco") or [])
            self.cargo_desde_blob = True
            return True
        except Exception:
            return False

    def _compilar_y_exportar_blobs(self) -> None:
        import torch
        from motor.gguf import cargar_tensores_gguf, identidad_artefacto
        from motor.red import TalGPU

        t_nv0 = time.perf_counter()
        ident = identidad_artefacto(self.tal_path)
        self.sha256_tal = str(ident["sha256"])
        sha12 = self.sha256_tal[:12]

        meta_gguf, state = cargar_tensores_gguf(self.tal_path, validar_arquitectura=True)
        raw_bank = meta_gguf.get("tal.corpus_jsonl", "[]")
        try:
            bank = json.loads(raw_bank)
        except json.JSONDecodeError:
            bank = [json.loads(ln) for ln in raw_bank.splitlines() if ln.strip()]
        self.banco = [p for p in bank if isinstance(p, dict) and p.get("pregunta") and p.get("respuesta")]
        self.parametros = sum(int(t.numel()) for t in state.values())

        tal = TalGPU.desde_state_dict(state, torch.device("cpu")).eval()

        class _TalPrefillSeqCPU(torch.nn.Module):
            def __init__(self, mod: TalGPU, L: int = PREFILL_L):
                super().__init__()
                self.emb = mod.embedding
                self.L = L
                self.w_ih = torch.nn.ParameterList([getattr(mod.recurrente, f"weight_ih_l{i}") for i in range(NUM_LAYERS)])
                self.w_hh = torch.nn.ParameterList([getattr(mod.recurrente, f"weight_hh_l{i}") for i in range(NUM_LAYERS)])
                self.b_ih = torch.nn.ParameterList([getattr(mod.recurrente, f"bias_ih_l{i}") for i in range(NUM_LAYERS)])
                self.b_hh = torch.nn.ParameterList([getattr(mod.recurrente, f"bias_hh_l{i}") for i in range(NUM_LAYERS)])
                self.out = mod.salida

            def forward(self, toks, mask, h0, h1, h2, h3, ruido):
                xs = self.emb(toks)
                for t in range(self.L):
                    x = xs[t : t + 1]
                    m = mask[t : t + 1]
                    hs = [h0, h1, h2, h3]
                    nhs = []
                    for i in range(NUM_LAYERS):
                        hp = hs[i]
                        gi = torch.nn.functional.linear(x, self.w_ih[i], self.b_ih[i])
                        gh = torch.nn.functional.linear(hp, self.w_hh[i], self.b_hh[i])
                        r_i, z_i, n_i = gi.chunk(3, dim=-1)
                        r_h, z_h, n_h = gh.chunk(3, dim=-1)
                        r = torch.sigmoid(r_i + r_h)
                        z = torch.sigmoid(z_i + z_h)
                        n = torch.tanh(n_i + r * n_h)
                        h_upd = m * ((1.0 - z) * n + z * hp) + (1.0 - m) * hp
                        x = h_upd
                        nhs.append(h_upd)
                    h0, h1, h2, h3 = nhs[0], nhs[1], nhs[2], nhs[3]
                lg = self.out(h3)
                lg = torch.where(lg < lg.amax(-1, keepdim=True) - CORTE_LOGIT, lg - 1e4, lg)
                nxt = torch.argmax(lg + ruido, dim=-1).to(torch.int32)  # ruido=0 -> exacto
                return nxt, h0, h1, h2, h3

        class _TalRafagaCPU(torch.nn.Module):
            def __init__(self, mod: TalGPU, pasos: int = DECODE_K):
                super().__init__()
                self.emb = mod.embedding
                self.pasos = pasos
                self.w_ih = torch.nn.ParameterList([getattr(mod.recurrente, f"weight_ih_l{i}") for i in range(NUM_LAYERS)])
                self.w_hh = torch.nn.ParameterList([getattr(mod.recurrente, f"weight_hh_l{i}") for i in range(NUM_LAYERS)])
                self.b_ih = torch.nn.ParameterList([getattr(mod.recurrente, f"bias_ih_l{i}") for i in range(NUM_LAYERS)])
                self.b_hh = torch.nn.ParameterList([getattr(mod.recurrente, f"bias_hh_l{i}") for i in range(NUM_LAYERS)])
                self.out = mod.salida

            def forward(self, tok, h0, h1, h2, h3, ruido):
                outs = []
                cur = tok
                for paso in range(self.pasos):
                    x = self.emb(cur)
                    hs = [h0, h1, h2, h3]
                    nhs = []
                    for i in range(NUM_LAYERS):
                        hp = hs[i]
                        gi = torch.nn.functional.linear(x, self.w_ih[i], self.b_ih[i])
                        gh = torch.nn.functional.linear(hp, self.w_hh[i], self.b_hh[i])
                        r_i, z_i, n_i = gi.chunk(3, dim=-1)
                        r_h, z_h, n_h = gh.chunk(3, dim=-1)
                        r = torch.sigmoid(r_i + r_h)
                        z = torch.sigmoid(z_i + z_h)
                        n = torch.tanh(n_i + r * n_h)
                        x = (1.0 - z) * n + z * hp
                        nhs.append(x)
                    h0, h1, h2, h3 = nhs[0], nhs[1], nhs[2], nhs[3]
                    lg = self.out(x)
                    lg = torch.where(lg < lg.amax(-1, keepdim=True) - CORTE_LOGIT, lg - 1e4, lg)
                    cur = torch.argmax(lg + ruido[paso : paso + 1], dim=-1).to(torch.int32)
                    outs.append(cur)
                return torch.cat(outs, dim=0), h0, h1, h2, h3

        class _TalPrefillBatchCPU(torch.nn.Module):
            def __init__(self, mod: TalGPU, B: int = BATCH_B, L: int = BATCH_L):
                super().__init__()
                self.emb = mod.embedding
                self.B = B
                self.L = L
                self.w_ih = torch.nn.ParameterList([getattr(mod.recurrente, f"weight_ih_l{i}") for i in range(NUM_LAYERS)])
                self.w_hh = torch.nn.ParameterList([getattr(mod.recurrente, f"weight_hh_l{i}") for i in range(NUM_LAYERS)])
                self.b_ih = torch.nn.ParameterList([getattr(mod.recurrente, f"bias_ih_l{i}") for i in range(NUM_LAYERS)])
                self.b_hh = torch.nn.ParameterList([getattr(mod.recurrente, f"bias_hh_l{i}") for i in range(NUM_LAYERS)])

            def forward(self, toks):
                xs = self.emb(toks)
                h0 = torch.zeros(self.B, HIDDEN_SIZE, dtype=xs.dtype)
                h1 = torch.zeros(self.B, HIDDEN_SIZE, dtype=xs.dtype)
                h2 = torch.zeros(self.B, HIDDEN_SIZE, dtype=xs.dtype)
                h3 = torch.zeros(self.B, HIDDEN_SIZE, dtype=xs.dtype)
                for t in range(self.L):
                    x = xs[:, t, :]
                    hs = [h0, h1, h2, h3]
                    nhs = []
                    for i in range(NUM_LAYERS):
                        hp = hs[i]
                        gi = torch.nn.functional.linear(x, self.w_ih[i], self.b_ih[i])
                        gh = torch.nn.functional.linear(hp, self.w_hh[i], self.b_hh[i])
                        r_i, z_i, n_i = gi.chunk(3, dim=-1)
                        r_h, z_h, n_h = gh.chunk(3, dim=-1)
                        r = torch.sigmoid(r_i + r_h)
                        z = torch.sigmoid(z_i + z_h)
                        n = torch.tanh(n_i + r * n_h)
                        x = (1.0 - z) * n + z * hp
                        nhs.append(x)
                    h0, h1, h2, h3 = nhs[0], nhs[1], nhs[2], nhs[3]
                return h3

        ov_pref = _comprimir_pesos_int8(
            ov.convert_model(
                _TalPrefillSeqCPU(tal, PREFILL_L).eval(),
                example_input=(
                    torch.zeros(PREFILL_L, dtype=torch.int32),
                    torch.ones(PREFILL_L, 1),
                    torch.zeros(1, HIDDEN_SIZE),
                    torch.zeros(1, HIDDEN_SIZE),
                    torch.zeros(1, HIDDEN_SIZE),
                    torch.zeros(1, HIDDEN_SIZE),
                    torch.zeros(1, 258),
                ),
                input=[
                    ("toks", ov.PartialShape([PREFILL_L]), ov.Type.i32),
                    ("mask", ov.PartialShape([PREFILL_L, 1]), ov.Type.f32),
                    ("h0", ov.PartialShape([1, HIDDEN_SIZE]), ov.Type.f32),
                    ("h1", ov.PartialShape([1, HIDDEN_SIZE]), ov.Type.f32),
                    ("h2", ov.PartialShape([1, HIDDEN_SIZE]), ov.Type.f32),
                    ("h3", ov.PartialShape([1, HIDDEN_SIZE]), ov.Type.f32),
                    ("ruido", ov.PartialShape([1, 258]), ov.Type.f32),
                ],
            )
        )
        ov_dec = _comprimir_pesos_int8(
            ov.convert_model(
                _TalRafagaCPU(tal, DECODE_K).eval(),
                example_input=(
                    torch.tensor([BOS], dtype=torch.int32),
                    torch.zeros(1, HIDDEN_SIZE),
                    torch.zeros(1, HIDDEN_SIZE),
                    torch.zeros(1, HIDDEN_SIZE),
                    torch.zeros(1, HIDDEN_SIZE),
                    torch.zeros(DECODE_K, 258),
                ),
                input=[
                    ("tok", ov.PartialShape([1]), ov.Type.i32),
                    ("h0", ov.PartialShape([1, HIDDEN_SIZE]), ov.Type.f32),
                    ("h1", ov.PartialShape([1, HIDDEN_SIZE]), ov.Type.f32),
                    ("h2", ov.PartialShape([1, HIDDEN_SIZE]), ov.Type.f32),
                    ("h3", ov.PartialShape([1, HIDDEN_SIZE]), ov.Type.f32),
                    ("ruido", ov.PartialShape([DECODE_K, 258]), ov.Type.f32),
                ],
            )
        )
        ov_batch = _comprimir_pesos_int8(
            ov.convert_model(
                _TalPrefillBatchCPU(tal, BATCH_B, BATCH_L).eval(),
                example_input=(torch.zeros(BATCH_B, BATCH_L, dtype=torch.int32),),
                input=[("toks", ov.PartialShape([BATCH_B, BATCH_L]), ov.Type.i32)],
            )
        )

        comp_pref = self.core.compile_model(ov_pref, "CPU", self._cfg_lat)
        comp_dec = self.core.compile_model(ov_dec, "CPU", self._cfg_lat)
        comp_batch = self.core.compile_model(ov_batch, "CPU", self._cfg_thr)

        n_pref = f"tal_cpu_v3_{sha12}_int8_pref32.blob"
        n_dec = f"tal_cpu_v3_{sha12}_int8_dec32.blob"
        n_batch = f"tal_cpu_v3_{sha12}_int8_batch32x64.blob"

        for comp, nombre in ((comp_pref, n_pref), (comp_dec, n_dec), (comp_batch, n_batch)):
            buf = io.BytesIO()
            comp.export_model(buf)
            (self.cache_dir / nombre).write_bytes(buf.getvalue())

        self._req_pref = comp_pref.create_infer_request()
        self._req_dec = comp_dec.create_infer_request()
        self._req_batch = comp_batch.create_infer_request()
        self._blob_batch_path = self.cache_dir / n_batch
        self.cargo_desde_blob = False

        dt = max(1e-6, time.perf_counter() - t_nv0)
        sz = self.tal_path.stat().st_size
        self.stats_carga_nvme = {
            "mb_leidos": round(sz / 1048576.0, 2),
            "carga_nvme_mmap_ms": round(dt * 1000.0, 2),
            "velocidad_mb_s": round((sz / 1048576.0) / dt, 1),
            "mmap_zero_copy": False,
            "desde_blob": False,
        }

        st = self.tal_path.stat()
        meta_out = {
            "version_formato": FORMATO_CACHE_CPU,
            "ov_version": ov.__version__,
            "tal_size": st.st_size,
            "tal_mtime_ns": st.st_mtime_ns,
            "sha256": self.sha256_tal,
            "parametros": self.parametros,
            "banco": self.banco,
            "blobs": {
                "pref32": n_pref,
                "dec32": n_dec,
                "batch32x64": n_batch,
            },
        }
        self._meta_path().write_text(json.dumps(meta_out, ensure_ascii=False), "utf-8")

    def _asegurar_batch_req(self) -> None:
        if self._req_batch is not None:
            return
        if self._blob_batch_path is None or not self._blob_batch_path.is_file():
            self._compilar_y_exportar_blobs()
            return
        comp_batch, _ = self._importar_blob_mmap(self._blob_batch_path, self._cfg_thr)
        self._req_batch = comp_batch.create_infer_request()

    def _vector_consulta_pref(self, consulta: str) -> np.ndarray:
        """Calcula el embedding GRU de consulta (64 bytes padded con espacio) usando req_pref sin cargar batch blob."""
        q_bytes = np.full((BATCH_L,), 32, dtype=np.int32)
        crudo = np.frombuffer(consulta.strip().encode("utf-8", errors="ignore")[:BATCH_L], dtype=np.uint8).astype(np.int32)
        q_bytes[: len(crudo)] = crudo
        mask = np.ones((PREFILL_L, 1), dtype=np.float32)

        h0 = np.zeros((1, HIDDEN_SIZE), dtype=np.float32)
        h1 = h0.copy()
        h2 = h0.copy()
        h3 = h0.copy()
        for off in range(0, BATCH_L, PREFILL_L):
            outs = list(
                self._req_pref.infer(
                    {"toks": q_bytes[off : off + PREFILL_L], "mask": mask, "h0": h0, "h1": h1, "h2": h2, "h3": h3, "ruido": self._ruido((1, 258), 0.0)}
                ).values()
            )
            h0, h1, h2, h3 = outs[1], outs[2], outs[3], outs[4]

        v = h3[0].astype(np.float32)
        return v / max(float(np.linalg.norm(v)), 1e-8)

    def _prefill_masivo_nvme(
        self,
        raw_bytes: bytes | memoryview,
        consulta: str = "",
        top_k_bloques: int = 2,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        n_bytes = min(len(raw_bytes), CONTEXTO_MAX_CPU)
        raw_slice = raw_bytes[:n_bytes]
        if n_bytes == 0:
            return {
                "modo": "cpu_int8_nvme_mmap",
                "tokens_entrada": 0,
                "prefill_ms": 0.0,
                "prefill_tok_s": 0.0,
                "bloques_procesados": 0,
                "cache_nvme_hit": False,
                "nvme_mmap_ms": 0.0,
                "fragmentos_relevantes": [],
            }

        digest = CacheContextoNvmeCpu.calcular_clave(raw_slice, HIDDEN_SIZE, NUM_LAYERS, BATCH_L)
        hit = self.cache_nvme.consultar_mmap(digest, chunk_len=BATCH_L)
        if hit is not None:
            mat_bloques = hit["mat_bloques"]
            n_bloques = int(hit["n_bloques"])
            normas = np.linalg.norm(mat_bloques, axis=1, keepdims=True)
            vecs_norm = mat_bloques / np.maximum(normas, 1e-8)
            fragmentos: list[dict[str, Any]] = []
            if consulta.strip():
                q_vec = self._vector_consulta_pref(consulta)
                sims = vecs_norm @ q_vec
                k_eff = min(top_k_bloques, n_bloques)
                idxs = np.argsort(-sims)[:k_eff]
                pares = [(float(sims[int(b_i)]), int(b_i)) for b_i in idxs]
                fragmentos = CacheContextoNvmeCpu.leer_fragmentos_mmap(
                    hit["ruta"], int(hit["off_raw"]), int(hit["n_bytes_raw"]), int(hit["chunk_len"]), pares
                )
            dt = max(1e-6, time.perf_counter() - t0)
            return {
                "modo": "nvme_cache_mmap_zero_copy",
                "tokens_entrada": n_bytes,
                "prefill_ms": round(dt * 1000.0, 2),
                "prefill_tok_s": round(n_bytes / dt, 1),
                "bloques_procesados": n_bloques,
                "cache_nvme_hit": True,
                "nvme_mmap_ms": hit["nvme_mmap_ms"],
                "fragmentos_relevantes": fragmentos,
            }

        # MISS: importar lazy batch blob si no está cargado y procesar en 10 núcleos
        self._asegurar_batch_req()
        n_bloques = max(1, math.ceil(n_bytes / BATCH_L))
        mat = np.full((n_bloques, BATCH_L), 32, dtype=np.int32)
        arr_u8 = np.frombuffer(raw_slice, dtype=np.uint8).astype(np.int32)
        for b in range(n_bloques):
            s0 = b * BATCH_L
            pedazo = arr_u8[s0 : min(n_bytes, s0 + BATCH_L)]
            mat[b, : len(pedazo)] = pedazo

        n_lotes = math.ceil(n_bloques / BATCH_B)
        h_partes: list[np.ndarray] = []
        for l_idx in range(n_lotes):
            s0 = l_idx * BATCH_B
            s1 = min(n_bloques, s0 + BATCH_B)
            lote = np.full((BATCH_B, BATCH_L), 32, dtype=np.int32)
            lote[: s1 - s0] = mat[s0:s1]
            res = self._req_batch.infer({"toks": lote})
            h3_out = np.asarray(list(res.values())[0], dtype=np.float32)
            h_partes.append(h3_out[: s1 - s0].copy())

        mat_bloques = np.vstack(h_partes)
        raw_bytes_eff = bytes(raw_slice)
        info_save = self.cache_nvme.guardar_atomico(digest, mat_bloques, raw_bytes_eff, chunk_len=BATCH_L)

        normas = np.linalg.norm(mat_bloques, axis=1, keepdims=True)
        vecs_norm = mat_bloques / np.maximum(normas, 1e-8)
        fragmentos = []
        if consulta.strip():
            q_vec = self._vector_consulta_pref(consulta)
            sims = vecs_norm @ q_vec
            k_eff = min(top_k_bloques, n_bloques)
            idxs = np.argsort(-sims)[:k_eff]
            for idx_b in idxs:
                b_i = int(idx_b)
                s0 = b_i * BATCH_L
                frag = raw_bytes_eff[s0 : min(n_bytes, s0 + BATCH_L * 4)].decode("utf-8", errors="replace").strip()
                if frag:
                    fragmentos.append({"bloque": b_i, "similitud": round(float(sims[b_i]), 4), "texto": frag})

        dt = max(1e-6, time.perf_counter() - t0)
        return {
            "modo": "cpu_10c_int8_bloques",
            "tokens_entrada": n_bytes,
            "prefill_ms": round(dt * 1000.0, 2),
            "prefill_tok_s": round(n_bytes / dt, 1),
            "bloques_procesados": n_bloques,
            "cache_nvme_hit": False,
            "nvme_guardado_ms": info_save["guardado_ms"],
            "fragmentos_relevantes": fragmentos,
        }

    def generar(
        self,
        pregunta: str,
        limite: int = 220,
        contexto_largo: str | None = None, temperatura: float = 0.0,
        archivo_contexto: str | Path | None = None,
    ) -> dict[str, Any]:
        temperatura_actual = float(temperatura)
        t0 = time.perf_counter()
        prefill_info: dict[str, Any] | None = None

        if archivo_contexto and Path(archivo_contexto).is_file():
            ruta_ctx = Path(archivo_contexto)
            with ruta_ctx.open("rb") as f:
                with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                    if len(mm) > 4096:
                        mv = memoryview(mm)
                        try:
                            prefill_info = self._prefill_masivo_nvme(mv, consulta=pregunta, top_k_bloques=2)
                        finally:
                            mv.release()
                    else:
                        contexto_largo = bytes(mm).decode("utf-8", errors="ignore")

        ctx_clean = (contexto_largo or "").strip()
        if prefill_info is None and ctx_clean and len(ctx_clean.encode("utf-8", errors="ignore")) > 4096:
            raw_ctx = ctx_clean.encode("utf-8", errors="ignore")
            prefill_info = self._prefill_masivo_nvme(raw_ctx, consulta=pregunta, top_k_bloques=2)

        if prefill_info is not None:
            resumen_ctx = " ".join(f["texto"][:260] for f in prefill_info["fragmentos_relevantes"][:2])
            prompt_txt = (
                f"Pregunta: {pregunta.strip()}\nContexto: {resumen_ctx}\nTal: "
                if resumen_ctx
                else f"Pregunta: {pregunta.strip()}\nTal: "
            )
            raw_pref = prompt_txt.encode("utf-8")[:4096]
        elif ctx_clean:
            prompt_txt = f"Pregunta: {pregunta.strip()}\nContexto: {ctx_clean}\nTal: "
            raw_pref = prompt_txt.encode("utf-8")[:8190]
        else:
            prompt_txt = f"Pregunta: {pregunta.strip()}\nTal: "
            raw_pref = prompt_txt.encode("utf-8")[:8190]

        pref = [BOS, *raw_pref]
        h0 = np.zeros((1, HIDDEN_SIZE), dtype=np.float32)
        h1 = h0.copy()
        h2 = h0.copy()
        h3 = h0.copy()

        t_pref0 = time.perf_counter()
        primer_tok = BOS
        for off in range(0, len(pref), PREFILL_L):
            seg = pref[off : off + PREFILL_L]
            toks_p = np.zeros((PREFILL_L,), dtype=np.int32)
            mask_p = np.zeros((PREFILL_L, 1), dtype=np.float32)
            toks_p[: len(seg)] = seg
            mask_p[: len(seg), 0] = 1.0
            outs_p = list(
                self._req_pref.infer(
                    {"toks": toks_p, "mask": mask_p, "h0": h0, "h1": h1, "h2": h2, "h3": h3, "ruido": self._ruido((1, 258), temperatura_actual)}
                ).values()
            )
            primer_tok = int(outs_p[0][0])
            h0, h1, h2, h3 = outs_p[1], outs_p[2], outs_p[3], outs_p[4]

        t_dec0 = time.perf_counter()
        salida: list[int] = []
        if primer_tok not in (BOS, EOS):
            salida.append(primer_tok)
            cur = primer_tok
            while len(salida) < limite:
                outs_d = list(
                    self._req_dec.infer(
                        {"tok": np.array([cur], dtype=np.int32), "h0": h0, "h1": h1, "h2": h2, "h3": h3, "ruido": self._ruido((DECODE_K, 258), temperatura_actual)}
                    ).values()
                )
                bloque = outs_d[0].tolist()
                h0, h1, h2, h3 = outs_d[1], outs_d[2], outs_d[3], outs_d[4]
                detener = False
                for tk in bloque:
                    ti = int(tk)
                    if ti in (BOS, EOS) or (len(salida) >= 12 and all(x == ti for x in salida[-12:])):
                        detener = True
                        break
                    salida.append(ti)
                    if len(salida) >= limite:
                        detener = True
                        break
                if detener:
                    break
                cur = salida[-1]

        t_dec1 = time.perf_counter()
        dt_dec = max(1e-6, t_dec1 - t_dec0)
        dt_pref_seq = round((t_dec0 - t_pref0) * 1000.0, 2)
        dt_tot = round((t_dec1 - t0) * 1000.0, 2)
        texto = decodificar_bytes_seguros_py(salida, hasta_limite=limite).strip()
        n_out = len(salida)

        return {
            "texto": texto or "La red terminó sin generar una respuesta.",
            "tokens_entrada": prefill_info["tokens_entrada"] if prefill_info else len(pref),
            "tokens_salida": n_out,
            "prefill_ms": prefill_info["prefill_ms"] if prefill_info else dt_pref_seq,
            "decode_ms": round(dt_dec * 1000.0, 2),
            "decode_tok_s": round(n_out / dt_dec, 1) if n_out > 0 else 0.0,
            "total_ms": dt_tot,
            "prefill_masivo": prefill_info,
        }
