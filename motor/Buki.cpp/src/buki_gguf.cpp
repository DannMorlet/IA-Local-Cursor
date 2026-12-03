#include "buki.hpp"

#include <cstring>
#include <filesystem>

#ifdef _WIN32
#define NOMINMAX
#include <windows.h>
#endif

namespace buki {

namespace {

inline uint32_t leer_u32(const uint8_t* p, size_t& off, size_t max_len) {
    if (off + 4 > max_len) return 0;
    uint32_t v = 0;
    std::memcpy(&v, p + off, 4);
    off += 4;
    return v;
}

inline uint64_t leer_u64(const uint8_t* p, size_t& off, size_t max_len) {
    if (off + 8 > max_len) return 0;
    uint64_t v = 0;
    std::memcpy(&v, p + off, 8);
    off += 8;
    return v;
}

inline std::string leer_str(const uint8_t* p, size_t& off, size_t max_len) {
    uint64_t n = leer_u64(p, off, max_len);
    if (off + n > max_len) return {};
    std::string s(reinterpret_cast<const char*>(p + off), static_cast<size_t>(n));
    off += static_cast<size_t>(n);
    return s;
}

inline size_t bytes_escalar_gguf(uint32_t t) {
    switch (t) {
        case 0: case 1: case 7: return 1;
        case 2: case 3: return 2;
        case 4: case 5: case 6: return 4;
        case 10: case 11: case 12: return 8;
        default: return 0;
    }
}

inline size_t bytes_tipo_tensor(uint32_t ggml_type, uint64_t numel) {
    switch (ggml_type) {
        case 0:  return static_cast<size_t>(numel * 4);       // F32
        case 1:  return static_cast<size_t>(numel * 2);       // F16
        case 30: return static_cast<size_t>(numel * 2);       // BF16
        case 8:  return static_cast<size_t>((numel / 32) * 34); // Q8_0
        default: return static_cast<size_t>(numel * 4);
    }
}

} // namespace

bool cargar_gguf_mmap(const std::string& ruta, ModeloGguf& out, std::string& error) {
    out = ModeloGguf{};
    out.ruta = ruta;

#ifdef _WIN32
    HANDLE hFile = CreateFileA(ruta.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, nullptr);
    if (hFile == INVALID_HANDLE_VALUE) {
        error = "Buki.cpp no pudo abrir el archivo GGUF: " + ruta;
        return false;
    }
    LARGE_INTEGER sz{};
    if (!GetFileSizeEx(hFile, &sz) || sz.QuadPart < 24) {
        CloseHandle(hFile);
        error = "Archivo GGUF vacío o truncado.";
        return false;
    }
    HANDLE hMap = CreateFileMappingA(hFile, nullptr, PAGE_READONLY, 0, 0, nullptr);
    CloseHandle(hFile);
    if (!hMap) {
        error = "No se pudo mapear el archivo GGUF en memoria virtual.";
        return false;
    }
    const auto* base = static_cast<const uint8_t*>(MapViewOfFile(hMap, FILE_MAP_READ, 0, 0, 0));
    CloseHandle(hMap);
    if (!base) {
        error = "Falló MapViewOfFile sobre el GGUF.";
        return false;
    }
    out.base_ptr = base;
    out.file_size = static_cast<size_t>(sz.QuadPart);
#else
    error = "Mapeo zero-copy implementado para Windows x64.";
    return false;
#endif

    if (std::memcmp(out.base_ptr, "GGUF", 4) != 0) {
        cerrar_gguf_mmap(out);
        error = "Encabezado mágico GGUF inválido.";
        return false;
    }

    size_t off = 4;
    out.version = leer_u32(out.base_ptr, off, out.file_size);
    uint64_t n_tensors = leer_u64(out.base_ptr, off, out.file_size);
    uint64_t n_kv = leer_u64(out.base_ptr, off, out.file_size);
    if (out.version != 3) {
        cerrar_gguf_mmap(out);
        error = "Buki.cpp requiere GGUF v3.";
        return false;
    }

    uint64_t alignment = 32;
    for (uint64_t i = 0; i < n_kv; ++i) {
        std::string k = leer_str(out.base_ptr, off, out.file_size);
        uint32_t t = leer_u32(out.base_ptr, off, out.file_size);
        if (t == 8) {
            out.meta_str[k] = leer_str(out.base_ptr, off, out.file_size);
        } else if (t == 9) {
            uint32_t et = leer_u32(out.base_ptr, off, out.file_size);
            uint64_t cnt = leer_u64(out.base_ptr, off, out.file_size);
            if (et == 8) {
                for (uint64_t j = 0; j < cnt; ++j) (void)leer_str(out.base_ptr, off, out.file_size);
            } else {
                off += static_cast<size_t>(cnt * bytes_escalar_gguf(et));
            }
        } else {
            size_t b = bytes_escalar_gguf(t);
            if (k == "general.alignment" && t == 4 && off + 4 <= out.file_size) {
                uint32_t al = 32;
                std::memcpy(&al, out.base_ptr + off, 4);
                alignment = al ? al : 32;
            }
            off += b;
        }
    }

    out.tensores.reserve(static_cast<size_t>(n_tensors));
    uint32_t capas = 0;
    for (uint64_t i = 0; i < n_tensors; ++i) {
        TensorInfo ti;
        ti.nombre = leer_str(out.base_ptr, off, out.file_size);
        uint32_t nd = leer_u32(out.base_ptr, off, out.file_size);
        ti.forma.resize(nd);
        uint64_t numel = 1;
        for (uint32_t d = 0; d < nd; ++d) {
            uint64_t dim = leer_u64(out.base_ptr, off, out.file_size);
            ti.forma[nd - 1 - d] = dim; // invertir a orden fila-mayor PyTorch/CUDA
            numel *= dim;
        }
        ti.ggml_type = leer_u32(out.base_ptr, off, out.file_size);
        ti.offset_bytes = leer_u64(out.base_ptr, off, out.file_size);
        ti.tamano_bytes = bytes_tipo_tensor(ti.ggml_type, numel);
        out.total_parametros += numel;

        if (ti.nombre == "embedding.weight" && ti.forma.size() == 2) {
            out.vocab_size = static_cast<uint32_t>(ti.forma[0]);
            out.hidden_size = static_cast<uint32_t>(ti.forma[1]);
        }
        if (ti.nombre.rfind("recurrente.weight_ih_l", 0) == 0) {
            ++capas;
        }
        out.tensores.push_back(std::move(ti));
    }
    if (capas > 0) out.num_layers = capas;
    out.data_start = ((off + alignment - 1) / alignment) * alignment;
    return true;
}

void cerrar_gguf_mmap(ModeloGguf& m) {
#ifdef _WIN32
    if (m.base_ptr) {
        UnmapViewOfFile(m.base_ptr);
        m.base_ptr = nullptr;
    }
#endif
    m.file_size = 0;
}

} // namespace buki
