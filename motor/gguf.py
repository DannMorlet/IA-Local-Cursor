"""Lector, validador estricto y exportador GGUF v3 para Tal v2."""

from __future__ import annotations

import hashlib
import os
import struct
from pathlib import Path
import numpy as np
import torch

_SCALAR_BYTES = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
_GGML_ITEM_BYTES = {0: 4, 30: 2}
_ARCH_COMPAT_TAL = {"tal", "tal_v2"}


def _leer_exacto(f, n: int, etiqueta: str) -> bytes:
    data = f.read(n)
    if len(data) != n:
        raise ValueError(f"Encabezado o sección GGUF truncada al leer {etiqueta} (esperados {n} bytes, leídos {len(data)}).")
    return data


def identidad_artefacto(ruta: Path, bloque: int = 1048576) -> dict[str, object]:
    """Calcula SHA-256 independiente y longitud exacta en bytes del archivo."""
    p = Path(ruta)
    h = hashlib.sha256()
    total = 0
    with p.open("rb") as f:
        while chunk := f.read(bloque):
            h.update(chunk)
            total += len(chunk)
    return {"ruta": str(p), "bytes": total, "sha256": h.hexdigest()}


def _pack_str(s: str) -> bytes:
    b = s.encode("utf-8")
    return struct.pack("<Q", len(b)) + b


def _codificar_q8_0(tensor: torch.Tensor) -> bytes:
    valores = tensor.detach().cpu().to(torch.float32).contiguous().numpy().reshape(-1)
    if valores.size % 32:
        raise ValueError("Cola o tamaño de tensor incompatible con Q8_0: debe ser divisible entre 32.")
    bloques = valores.reshape(-1, 32)
    salida = bytearray()
    for bloque in bloques:
        escala = float(np.max(np.abs(bloque))) / 127.0
        if not np.isfinite(escala):
            raise ValueError("No se puede cuantizar Q8_0 con valores no finitos.")
        if escala == 0.0:
            escala = 1.0
        cuantizados = np.rint(bloque / escala).clip(-127, 127).astype(np.int8)
        salida.extend(np.asarray([escala], dtype=np.float16).tobytes())
        salida.extend(cuantizados.tobytes())
    return bytes(salida)


def _decodificar_q8_0(raw: bytes, shape: list[int]) -> torch.Tensor:
    cantidad = int(np.prod(shape))
    if cantidad % 32 or len(raw) != (cantidad // 32) * 34:
        raise ValueError("El bloque GGUF Q8_0 tiene una cola o tamaño inválido.")
    bloques = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 34)
    escalas = bloques[:, :2].copy().view(np.float16).reshape(-1).astype(np.float32)
    cuantizados = bloques[:, 2:].copy().view(np.int8).astype(np.float32)
    valores = (cuantizados * escalas[:, None]).reshape(shape).copy()
    return torch.from_numpy(valores)


def _nbytes_tensor(numel: int, ggml_type: int) -> int:
    if ggml_type in _GGML_ITEM_BYTES:
        return numel * _GGML_ITEM_BYTES[ggml_type]
    if ggml_type == 8:
        if numel % 32 != 0:
            raise ValueError(f"Tensor Q8_0 con cola de tamaño incompatible: {numel} elementos.")
        return (numel // 32) * 34
    raise ValueError(f"Tipo GGML no soportado: {ggml_type}")


def inspeccionar_gguf(ruta_gguf: Path, validar_arquitectura: bool = False) -> dict[str, object]:
    """Inspecciona cabecera, metadatos, directorio de tensores y congruencia dimensional GGUF."""
    p = Path(ruta_gguf)
    if not p.is_file():
        raise FileNotFoundError(f"Archivo GGUF inexistente: {p}")
    tam_archivo = p.stat().st_size
    if tam_archivo < 24:
        raise ValueError(f"Encabezado truncado en {p.name}: tamaño {tam_archivo} < 24 bytes.")

    with p.open("rb") as f:
        magia = _leer_exacto(f, 4, "magia GGUF")
        if magia != b"GGUF":
            raise ValueError(f"Prefijo mágico inválido en {p.name}: {magia!r} (se esperaba b'GGUF').")
        version, n_tensors, n_kv = struct.unpack("<IQQ", _leer_exacto(f, 20, "versión y conteos"))
        if version != 3:
            raise ValueError(f"Versión GGUF de 32 bits no soportada en {p.name}: v{version} (se esperaba v3).")

        meta_str: dict[str, str] = {}
        meta_num: dict[str, object] = {}
        alin = 32
        for _ in range(n_kv):
            k_len = struct.unpack("<Q", _leer_exacto(f, 8, "longitud de clave"))[0]
            k = _leer_exacto(f, k_len, f"clave KV").decode("utf-8", "replace")
            t = struct.unpack("<I", _leer_exacto(f, 4, f"tipo KV de {k}"))[0]
            if t == 8:
                s_len = struct.unpack("<Q", _leer_exacto(f, 8, f"longitud cadena {k}"))[0]
                meta_str[k] = _leer_exacto(f, s_len, f"cadena {k}").decode("utf-8", "replace")
            elif t in _SCALAR_BYTES:
                raw = _leer_exacto(f, _SCALAR_BYTES[t], f"escalar {k}")
                if t == 4:
                    meta_num[k] = struct.unpack("<I", raw)[0]
                elif t == 5:
                    meta_num[k] = struct.unpack("<i", raw)[0]
                elif t == 6:
                    meta_num[k] = struct.unpack("<f", raw)[0]
                elif t == 7:
                    meta_num[k] = raw != b"\x00"
                elif t == 10:
                    meta_num[k] = struct.unpack("<Q", raw)[0]
                if k == "general.alignment" and t == 4:
                    alin = max(1, int(meta_num[k]))
            elif t == 9:
                et = struct.unpack("<I", _leer_exacto(f, 4, f"tipo arreglo {k}"))[0]
                cnt = struct.unpack("<Q", _leer_exacto(f, 8, f"conteo arreglo {k}"))[0]
                if et == 8:
                    for _ in range(cnt):
                        slen = struct.unpack("<Q", _leer_exacto(f, 8, f"elemento cadena {k}"))[0]
                        _leer_exacto(f, slen, f"texto arreglo {k}")
                elif et in _SCALAR_BYTES:
                    _leer_exacto(f, cnt * _SCALAR_BYTES[et], f"elementos arreglo {k}")
                else:
                    raise ValueError(f"Tipo de arreglo GGUF no soportado en {k}: {et}")
            else:
                raise ValueError(f"Tipo GGUF no soportado en {k}: {t}")

        infos = []
        for idx in range(n_tensors):
            n_len = struct.unpack("<Q", _leer_exacto(f, 8, f"longitud nombre tensor #{idx}"))[0]
            name = _leer_exacto(f, n_len, f"nombre tensor #{idx}").decode("utf-8", "replace")
            nd = struct.unpack("<I", _leer_exacto(f, 4, f"rank tensor {name}"))[0]
            gguf_dims = [struct.unpack("<Q", _leer_exacto(f, 8, f"dimensión tensor {name}"))[0] for _ in range(nd)]
            ggml_type, offset = struct.unpack("<IQ", _leer_exacto(f, 12, f"tipo/offset tensor {name}"))
            shape = list(reversed(gguf_dims))
            numel = 1
            for d in shape:
                numel *= int(d)
            nbytes = _nbytes_tensor(numel, ggml_type)
            infos.append({
                "name": name,
                "shape": shape,
                "gguf_dims": gguf_dims,
                "ggml_type": ggml_type,
                "offset": offset,
                "nbytes": nbytes,
            })

        pos = f.tell()
        data_start = ((pos + alin - 1) // alin) * alin
        if data_start > tam_archivo:
            raise ValueError(f"Encabezado truncado antes del bloque de tensores en {p.name}: {data_start} > {tam_archivo}.")
        for info in infos:
            fin = data_start + info["offset"] + info["nbytes"]
            if fin > tam_archivo:
                raise ValueError(
                    f"Offset fuera del cuerpo en tensor '{info['name']}': fin={fin} > tamaño_archivo={tam_archivo}."
                )

    arch = meta_str.get("general.architecture", "")
    if validar_arquitectura:
        nombres = {i["name"]: i for i in infos}
        if arch in _ARCH_COMPAT_TAL:
            if "embedding.weight" not in nombres or "salida.weight" not in nombres:
                raise ValueError(f"Arquitectura declarada '{arch}' incompatible con los tensores de Tal.")
            emb_shape = nombres["embedding.weight"]["shape"]
            decl_v = meta_num.get("tal.vocab_size")
            decl_h = meta_num.get("tal.embedding_length")
            decl_l = meta_num.get("tal.block_count")
            real_l = sum(1 for n in nombres if n.startswith("recurrente.weight_ih_l"))
            if decl_v is not None and int(decl_v) != emb_shape[0]:
                raise ValueError(f"Vocabulario declarado {decl_v} != forma real {emb_shape[0]}.")
            if decl_h is not None and int(decl_h) != emb_shape[1]:
                raise ValueError(f"Dimensión declarada {decl_h} != forma real {emb_shape[1]}.")
            if decl_l is not None and int(decl_l) != real_l:
                raise ValueError(f"Bloques declarados {decl_l} != capas reales {real_l}.")
        else:
            llama_soporte = arch in {"clip", "tal_audio"}
            if not llama_soporte:
                raise ValueError(
                    f"Nombre de arquitectura incorrecto o incompatible con el lector de Tal/llama.cpp: '{arch}'."
                )

    return {
        "archivo": str(p),
        "bytes": tam_archivo,
        "version": version,
        "alineacion": alin,
        "n_tensors": n_tensors,
        "n_kv": n_kv,
        "data_start": data_start,
        "meta_str": meta_str,
        "meta_num": meta_num,
        "infos": infos,
    }


def cargar_tensores_gguf(
    ruta_gguf: Path,
    nombres_filtro: set[str] | None = None,
    validar_arquitectura: bool = False,
) -> tuple[dict[str, str], dict[str, torch.Tensor]]:
    """Lee un archivo GGUF (F32, Q8_0 o BF16) validando integridad estructural y reconstruye state_dict PyTorch."""
    info = inspeccionar_gguf(ruta_gguf, validar_arquitectura=validar_arquitectura)
    data_start = int(info["data_start"])
    mm = np.memmap(ruta_gguf, dtype=np.uint8, mode="r")
    try:
        state: dict[str, torch.Tensor] = {}
        for item in info["infos"]:
            name = item["name"]
            if nombres_filtro is not None and name not in nombres_filtro:
                continue
            shape = item["shape"]
            ggml_type = item["ggml_type"]
            offset = item["offset"]
            numel = 1
            for d in shape:
                numel *= d
            ini = data_start + offset
            if ggml_type == 0:
                arr = np.frombuffer(mm, dtype=np.float32, count=numel, offset=ini).reshape(shape)
                state[name] = torch.from_numpy(arr.copy())
            elif ggml_type == 30:
                arr = np.frombuffer(mm, dtype=np.uint16, count=numel, offset=ini).reshape(shape)
                state[name] = torch.from_numpy(arr.copy()).view(torch.bfloat16)
            elif ggml_type == 8:
                raw = bytes(mm[ini : ini + (numel // 32) * 34])
                state[name] = _decodificar_q8_0(raw, shape)
            else:
                raise ValueError(f"Tensor GGUF no soportado: {name} (tipo={ggml_type})")
        return info["meta_str"], state
    finally:
        del mm


def escribir_gguf_v2(
    ruta_destino: Path,
    kvs: list[tuple[str, int, bytes]],
    state_dict: dict[str, torch.Tensor],
    quantization: str = "f32",
    sesgos_en_f32: bool = True,
) -> dict[str, object]:
    """Escribe GGUF v3 alineado a 32 bytes de forma atómica preservando sesgos en FP32 si sesgos_en_f32=True."""
    if quantization not in {"f32", "q8_0"}:
        raise ValueError(f"Cuantización no admitida: {quantization}")
    alin = 32
    tensor_infos = []
    tensor_blobs = []
    offset = 0
    for name, tensor in state_dict.items():
        t_cpu = tensor.detach().cpu().contiguous()
        shape = list(t_cpu.shape) or [1]
        gguf_dims = list(reversed(shape))
        es_sesgo = "bias" in name or t_cpu.ndim == 1
        if t_cpu.dtype == torch.bfloat16 and quantization == "f32":
            ggml_code = 30
            raw = t_cpu.view(torch.uint16).numpy().tobytes()
        else:
            t_f32 = t_cpu.to(torch.float32)
            es_q8 = (quantization == "q8_0") and (not (sesgos_en_f32 and es_sesgo)) and (t_f32.numel() % 32 == 0)
            ggml_code = 8 if es_q8 else 0
            raw = _codificar_q8_0(t_f32) if es_q8 else t_f32.numpy().tobytes()

        info = _pack_str(name) + struct.pack("<I", len(gguf_dims))
        for d in gguf_dims:
            info += struct.pack("<Q", int(d))
        info += struct.pack("<IQ", ggml_code, offset)
        tensor_infos.append(info)

        pad = (-len(raw)) % alin
        blob = raw + (b"\x00" * pad)
        tensor_blobs.append(blob)
        offset += len(blob)

    header = b"GGUF" + struct.pack("<IQQ", 3, len(tensor_infos), len(kvs))
    kv_bytes = b"".join(_pack_str(k) + struct.pack("<I", t) + v for k, t, v in kvs)
    t_info_bytes = b"".join(tensor_infos)
    pre_len = len(header) + len(kv_bytes) + len(t_info_bytes)
    pad_data = (-pre_len) % alin

    ruta_destino = Path(ruta_destino)
    ruta_destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta_destino.with_name(f"{ruta_destino.stem}.tmp.{os.getpid()}.gguf")
    try:
        with tmp.open("wb") as f:
            f.write(header)
            f.write(kv_bytes)
            f.write(t_info_bytes)
            f.write(b"\x00" * pad_data)
            for blob in tensor_blobs:
                f.write(blob)
            f.flush()
        inspeccionar_gguf(tmp, validar_arquitectura=False)
        tmp.replace(ruta_destino)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return identidad_artefacto(ruta_destino)
