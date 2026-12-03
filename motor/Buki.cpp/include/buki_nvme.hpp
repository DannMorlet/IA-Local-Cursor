#pragma once
// Buki.cpp v2 — Subsistema NVMe Gen 5 (IOCTL + mmap zero-copy + caché BUKICT01 + DMA pinned)
// Explota la baja latencia aleatoria FTL y ráfagas de caché DRAM de SSDs NVMe como BIWIN X570H PRO 1TB.

#include <cstddef>
#include <cstdint>
#include <string>

namespace buki {

struct NvmeCaps {
    bool disponible = false;
    std::string unidad;
    std::string modelo;
    std::string firmware;
    std::string bus_tipo;
    bool es_nvme = false;
    bool cache_escritura_hardware = false;
    bool mmap_zero_copy = true;
    bool pinned_dma_gpu = true;
};

#pragma pack(push, 1)
struct BukiCtxHeader {
    char magic[8];          // "BUKICT01"
    uint32_t version;       // 1
    uint32_t hidden_size;
    uint32_t num_layers;
    uint32_t chunk_len;
    uint32_t n_bloques;
    uint64_t n_bytes_raw;
    uint8_t digest[16];     // blake2b-128
    uint8_t reserved[16];
};
#pragma pack(pop)
static_assert(sizeof(BukiCtxHeader) == 64, "BukiCtxHeader debe medir exactamente 64 bytes.");

struct VistaCacheCtx {
    BukiCtxHeader hdr{};
    const uint8_t* base = nullptr;
    size_t file_size = 0;
    const uint16_t* mat_bloques_fp16 = nullptr;
    const uint16_t* h_final_fp16 = nullptr;
    const uint8_t* raw_utf8 = nullptr;
    void* win_file = nullptr;
    void* win_map = nullptr;
};

// Sondeo real Win32 IOCTL_STORAGE_QUERY_PROPERTY (modelo NVMe, firmware, bus NVMe, caché hardware)
NvmeCaps consultar_nvme(const std::string& ruta_referencia);

// Mapea zero-copy un archivo de caché de contexto 1M–100M+ (`BUKICT01`) directo desde el NVMe
bool abrir_cache_ctx_mmap(const std::string& ruta_buki_ctx, VistaCacheCtx& out, std::string& error);
void cerrar_cache_ctx_mmap(VistaCacheCtx& v);

} // namespace buki
