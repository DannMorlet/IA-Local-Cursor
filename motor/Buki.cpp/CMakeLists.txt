cmake_minimum_required(VERSION 3.24)
project(BukiCpp VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

option(BUKI_ENABLE_VULKAN "Habilitar backend Vulkan 1.3/1.4 con VK_KHR_cooperative_matrix (Tensor Cores)" ON)
option(BUKI_ENABLE_CUDA   "Habilitar backend CUDA SM 12.0 Blackwell Tensor Cores (cuBLASLt + CUDA Graphs)" ON)

find_package(Vulkan QUIET)
include(CheckLanguage)
check_language(CUDA)

set(BUKI_SOURCES
    src/buki_gguf.cpp
    src/buki_nvme.cpp
    src/buki_engine.cpp
    src/buki_vulkan.cpp
)

if(BUKI_ENABLE_CUDA AND CMAKE_CUDA_COMPILER)
    enable_language(CUDA)
    set(CMAKE_CUDA_STANDARD 20)
    set(CMAKE_CUDA_ARCHITECTURES "89;90;120")
    find_package(CUDAToolkit REQUIRED)
    list(APPEND BUKI_SOURCES src/buki_cuda_tc.cu)
    add_compile_definitions(BUKI_HAS_CUDA=1)
endif()

if(BUKI_ENABLE_VULKAN AND Vulkan_FOUND)
    add_compile_definitions(BUKI_HAS_VULKAN=1)
endif()

add_library(buki_core STATIC ${BUKI_SOURCES})
target_include_directories(buki_core PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)

if(BUKI_ENABLE_VULKAN AND Vulkan_FOUND)
    target_link_libraries(buki_core PUBLIC Vulkan::Vulkan)
endif()

if(BUKI_ENABLE_CUDA AND CMAKE_CUDA_COMPILER)
    target_link_libraries(buki_core PUBLIC CUDA::cudart CUDA::cublas CUDA::cublasLt)
endif()

add_executable(buki-server src/main.cpp)
target_link_libraries(buki-server PRIVATE buki_core)

if(MSVC)
    target_compile_options(buki_core PRIVATE $<$<COMPILE_LANGUAGE:CXX>:/O2 /arch:AVX2 /W4>)
    target_compile_options(buki-server PRIVATE $<$<COMPILE_LANGUAGE:CXX>:/O2 /arch:AVX2 /W4>)
endif()
