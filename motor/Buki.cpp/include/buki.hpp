#pragma once
// Buki.cpp — Motor de Inferencia Híbrido Vulkan (Cooperative Matrix) + CUDA SM 12.0 Tensor Cores
// Diseñado por Morlet para Matick (C:\IA\Matick\motor) y Tal.gguf (14.57M GRU O(1) en memoria).

#include <cstddef>
#include <cstdint>
#include <string>
#include <unordered_map>
#include <vector>

#include "buki_nvme.hpp"

namespace buki {

enum class Backend : uint32_t {
    AUTO = 0,
    HYBRID_VULKAN_CUDA = 1,  // Interop memoria externa Win32 Vulkan + CUDA SM 12.0 Tensor Cores
    VULKAN_COOPMAT = 2,      // Vulkan 1.3/1.4 + VK_KHR_cooperative_matrix / VK_NV_cooperative_matrix2
    CUDA_TENSOR = 3,         // CUDA SM 12.0 cuBLASLt FP16/BF16 Tensor Cores + CUDA Graphs
    CPU_AVX2 = 4,            // Respaldo portátil multi-hilo
};

enum class Precision : uint32_t {
    FP16_TC = 0,  // Tensor Cores FP16 (máximo throughput RTX 5060 Blackwell)
    BF16_TC = 1,  // Tensor Cores BF16
    FP32 = 2,
};

struct VulkanCaps {
    bool disponible = false;
    std::string gpu_nombre;
    std::string api_version;
    bool khr_cooperative_matrix = false;
    bool nv_cooperative_matrix2 = false;
    bool external_memory_win32 = false;
    bool external_semaphore_win32 = false;
    bool shader_float16_int8 = false;
    bool shader_bfloat16 = false;
};

struct CudaCaps {
    bool disponible = false;
    std::string gpu_nombre;
    int sm_major = 0;
    int sm_minor = 0;
    int multiprocessors = 0;
    double vram_total_mb = 0.0;
    bool cuda_graphs = false;
    bool tensor_cores_fp16 = false;
};

struct TensorInfo {
    std::string nombre;
    std::vector<uint64_t> forma;
    uint32_t ggml_type = 0;
    uint64_t offset_bytes = 0;
    uint64_t tamano_bytes = 0;
};

struct ModeloGguf {
    std::string ruta;
    uint32_t version = 0;
    uint32_t vocab_size = 258;
    uint32_t hidden_size = 768;
    uint32_t num_layers = 4;
    uint64_t total_parametros = 0;
    uint64_t data_start = 0;
    std::unordered_map<std::string, std::string> meta_str;
    std::vector<TensorInfo> tensores;
    // Vista mmap zero-copy sobre el archivo GGUF
    const uint8_t* base_ptr = nullptr;
    size_t file_size = 0;
};

struct Config {
    Backend backend = Backend::HYBRID_VULKAN_CUDA;
    Precision precision = Precision::FP16_TC;
    uint32_t max_contexto_entrada = 1'048'576;   // 1M+ tokens (bloques paralelos en Tensor Cores)
    uint32_t max_contexto_salida = 1'000'000;    // Hasta 1M tokens en modo multi-bloque paralelo
    uint32_t chunk_batch = 256;                  // Bloques simultáneos en prefill 1M
    uint32_t chunk_len = 512;                    // Largo por bloque en prefill paralelo
    uint32_t decode_batch_paralelo = 512;        // Secciones simultáneas para salida masiva >1M tok/s
    bool usar_cuda_graphs = true;
};

struct Metricas {
    double prefill_ms = 0.0;
    uint64_t tokens_entrada = 0;
    double prefill_tok_s = 0.0;
    double decode_ms = 0.0;
    uint64_t tokens_salida = 0;
    double decode_tok_s = 0.0;
    double vram_pico_mb = 0.0;
    std::string backend_activo;
};

// Lector GGUF v3 zero-copy (NVMe -> RAM mmap -> VRAM)
bool cargar_gguf_mmap(const std::string& ruta, ModeloGguf& out, std::string& error);
void cerrar_gguf_mmap(ModeloGguf& m);

// Sondeo real de Vulkan 1.4 + Cooperative Matrix + Win32 External Memory (interop CUDA)
VulkanCaps consultar_vulkan();

// Sondeo y backend CUDA SM 12.0 Tensor Cores (cuBLASLt + CUDA Graphs)
CudaCaps consultar_cuda();

class MotorBuki {
public:
    explicit MotorBuki(const Config& cfg = {});
    ~MotorBuki();

    bool cargar_modelo(const std::string& ruta_gguf, std::string& error);
    std::string generar_1stream(const std::string& prompt_utf8, uint32_t max_tokens, Metricas& m);
    bool benchmark_1m(Metricas& m_prefill, Metricas& m_1stream, Metricas& m_paralelo, std::string& error);

    const VulkanCaps& vulkan() const { return vk_caps_; }
    const CudaCaps& cuda() const { return cu_caps_; }
    const NvmeCaps& nvme() const { return nvme_caps_; }
    const ModeloGguf& modelo() const { return modelo_; }
    bool cargado() const { return cargado_; }

private:
    Config cfg_;
    VulkanCaps vk_caps_;
    CudaCaps cu_caps_;
    NvmeCaps nvme_caps_;
    ModeloGguf modelo_;
    bool cargado_ = false;
    void* impl_cuda_ = nullptr;
    void* impl_vulkan_ = nullptr;
};

} // namespace buki
