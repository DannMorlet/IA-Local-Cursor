#include "buki.hpp"

#include <iostream>
#include <string>

int main(int argc, char** argv) {
    buki::Config cfg{};
    buki::MotorBuki motor(cfg);

    std::string ruta = (argc >= 2) ? argv[1] : R"(C:\IA\Matick\modelo IA\Tal.gguf)";
    std::string err;
    bool ok = motor.cargar_modelo(ruta, err);

    const auto& vk = motor.vulkan();
    const auto& cu = motor.cuda();
    const auto& nv = motor.nvme();
    std::cout << "{"
              << "\"motor\":\"Buki.cpp\","
              << "\"ok\":" << (ok ? "true" : "false") << ","
              << "\"gguf_params\":" << motor.modelo().total_parametros << ","
              << "\"vulkan_ok\":" << (vk.disponible ? "true" : "false") << ","
              << "\"vulkan_gpu\":\"" << vk.gpu_nombre << "\","
              << "\"vulkan_coopmat\":" << (vk.khr_cooperative_matrix ? "true" : "false") << ","
              << "\"cuda_ok\":" << (cu.disponible ? "true" : "false") << ","
              << "\"cuda_gpu\":\"" << cu.gpu_nombre << "\","
              << "\"nvme_ok\":" << (nv.es_nvme ? "true" : "false") << ","
              << "\"nvme_modelo\":\"" << nv.modelo << "\""
              << "}\n";
    return ok ? 0 : 1;
}
