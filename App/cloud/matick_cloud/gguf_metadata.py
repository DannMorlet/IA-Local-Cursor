"""Lectura acotada de metadata GGUF para la ficha local de modelos."""
from __future__ import annotations

import re
import struct
from pathlib import Path

_SCALAR = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
_QUANT_NAMES = {
    0: "F32", 1: "F16", 2: "Q4_0", 3: "Q4_1", 7: "Q8_0",
    8: "Q5_0", 9: "Q5_1", 10: "Q2_K", 11: "Q3_K_S", 12: "Q3_K_M",
    13: "Q3_K_L", 14: "Q4_K_S", 15: "Q4_K_M", 16: "Q5_K_S",
    17: "Q5_K_M", 18: "Q6_K", 23: "IQ4_NL", 28: "BF16", 32: "BF16",
}
_ARCH_RE = re.compile(r"^[a-zA-Z0-9_.-]{1,96}$")


class _Reader:
    def __init__(self, stream):
        self.stream = stream

    def exact(self, count):
        if count < 0 or count > 64 * 1024 * 1024:
            raise ValueError("GGUF metadata field is oversized")
        data = self.stream.read(count)
        if len(data) != count:
            raise EOFError("GGUF metadata is truncated")
        return data

    def u32(self):
        return struct.unpack("<I", self.exact(4))[0]

    def u64(self):
        return struct.unpack("<Q", self.exact(8))[0]

    def string(self, retain=False):
        size = self.u64()
        if size > 8 * 1024 * 1024:
            raise ValueError("GGUF string is oversized")
        data = self.exact(size)
        return data.decode("utf-8", "replace") if retain else None

    def skip_value(self, value_type):
        if value_type == 8:
            self.string()
        elif value_type == 9:
            element_type = self.u32()
            count = self.u64()
            if count > 20_000_000:
                raise ValueError("GGUF array is oversized")
            if element_type == 8:
                for _ in range(count):
                    self.string()
            elif element_type in _SCALAR:
                self.stream.seek(count * _SCALAR[element_type], 1)
            else:
                raise ValueError("GGUF array type is unsupported")
        elif value_type in _SCALAR:
            self.stream.seek(_SCALAR[value_type], 1)
        else:
            raise ValueError("GGUF metadata type is unsupported")


def inspect_gguf(path: Path) -> dict:
    """Extrae campos conocidos sin cargar tensores ni leer el modelo completo."""
    result = {"format": "GGUF", "quantization": None, "chat_template_available": False}
    with path.open("rb") as stream:
        reader = _Reader(stream)
        if reader.exact(4) != b"GGUF":
            return result
        version = reader.u32()
        if version not in (2, 3):
            return result
        tensor_count = reader.u64()
        metadata_count = reader.u64()
        if tensor_count > 2_000_000 or metadata_count > 100_000:
            raise ValueError("GGUF header counts are oversized")
        result["gguf_version"] = version
        wanted = {"general.architecture", "general.name", "general.basename", "general.file_type",
                  "general.parameter_count", "general.quantization_version", "tokenizer.chat_template"}
        values = {}
        architecture = None
        for _ in range(metadata_count):
            key = reader.string(True)
            value_type = reader.u32()
            if key == "tokenizer.chat_template":
                result["chat_template_available"] = True
            keep = key in wanted or (architecture and key.startswith(architecture + "."))
            if keep and value_type in _SCALAR:
                raw = reader.exact(_SCALAR[value_type])
                if value_type in (0, 2, 4, 10):
                    value = int.from_bytes(raw, "little", signed=False)
                elif value_type in (1, 3, 5, 11):
                    value = int.from_bytes(raw, "little", signed=True)
                elif value_type in (6, 12):
                    value = struct.unpack("<f" if value_type == 6 else "<d", raw)[0]
                elif value_type == 7:
                    value = bool(raw[0])
                values[key] = value
            elif keep and value_type == 8:
                values[key] = reader.string(key != "tokenizer.chat_template")
                if key == "tokenizer.chat_template":
                    result["chat_template_available"] = True
            else:
                reader.skip_value(value_type)
            if key == "general.architecture" and isinstance(values.get(key), str):
                architecture = values[key]
        if architecture and _ARCH_RE.fullmatch(architecture):
            result["architecture"] = architecture
            for suffix, target in (("context_length", "context_length"),
                                   ("embedding_length", "embedding_length"),
                                   ("block_count", "block_count"),
                                   ("attention.head_count", "attention_heads"),
                                   ("attention.head_count_kv", "kv_heads")):
                value = values.get(architecture + "." + suffix)
                if isinstance(value, (int, float)) and value > 0:
                    result[target] = value
        name = values.get("general.name") or values.get("general.basename")
        if isinstance(name, str) and name:
            result["display_name"] = name[:240]
        parameter_count = values.get("general.parameter_count")
        if isinstance(parameter_count, int) and parameter_count > 0:
            result["parameter_count"] = parameter_count
        quant = values.get("general.file_type")
        if isinstance(quant, int):
            result["quantization"] = _QUANT_NAMES.get(quant, "GGUF file_type %d" % quant)
        if not result["quantization"]:
            match = re.search(r"(?i)(IQ\d+_[A-Z0-9]+|Q\d+_[A-Z0-9]+|BF16|F16|F32)", path.name)
            if match:
                result["quantization"] = match.group(1).upper()
    return result
