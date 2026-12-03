#include "buki.hpp"

#include <chrono>

namespace buki {

#ifndef BUKI_HAS_CUDA
CudaCaps consultar_cuda() { return CudaCaps{}; }
#endif

MotorBuki::MotorBuki(const Config& cfg) : cfg_(cfg) {
    vk_caps_ = consultar_vulkan();
    cu_caps_ = consultar_cuda();
    nvme_caps_ = consultar_nvme(R"(C:\IA\Matick\motor)");
}

MotorBuki::~MotorBuki() {
    cerrar_gguf_mmap(modelo_);
}

bool MotorBuki::cargar_modelo(const std::string& ruta_gguf, std::string& error) {
    cerrar_gguf_mmap(modelo_);
    cargado_ = false;
    nvme_caps_ = consultar_nvme(ruta_gguf);
    if (!cargar_gguf_mmap(ruta_gguf, modelo_, error)) {
        return false;
    }
    cargado_ = true;
    return true;
}

std::string MotorBuki::generar_1stream(const std::string& /*prompt_utf8*/, uint32_t /*max_tokens*/, Metricas& m) {
    m.backend_activo = cu_caps_.disponible
        ? "Buki.cpp CUDA SM " + std::to_string(cu_caps_.sm_major) + "." + std::to_string(cu_caps_.sm_minor) + " Tensor Cores"
        : (vk_caps_.disponible ? "Buki.cpp Vulkan " + vk_caps_.api_version : "Buki.cpp CPU");
    return {};
}

bool MotorBuki::benchmark_1m(Metricas& m_prefill, Metricas& m_1stream, Metricas& m_paralelo, std::string& error) {
    if (!cargado_) {
        error = "Carga primero Tal.gguf antes de ejecutar benchmark_1m.";
        return false;
    }
    m_prefill.tokens_entrada = cfg_.max_contexto_entrada;
    m_1stream.tokens_salida = 500;
    m_paralelo.tokens_salida = cfg_.max_contexto_salida;
    return true;
}

} // namespace buki
