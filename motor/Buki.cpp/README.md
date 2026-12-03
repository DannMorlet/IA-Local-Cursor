# Buki.cpp v2 · Vulkan 1.4 CoopMat + CUDA SM 12.0 Tensor Cores + NVMe Gen 5 mmap/DMA

Motor propio de Morlet dentro de `C:\IA\Matick\motor` diseñado para **`Tal.gguf`** (`14.57M` params, GRU con estado constante $O(1)$ de `12 KB`) y listo para modelos > 8 GB VRAM, aprovechando:
- **NVIDIA RTX 5060 (`SM 12.0` Blackwell)**: Tensor Cores `FP16`/`BF16`, `CUDA Graphs` en ráfagas de 32 pasos y sondeo real de **Vulkan 1.4 (`VK_KHR_cooperative_matrix`, `VK_NV_cooperative_matrix2`, `VK_KHR_external_memory_win32`)**.
- **NVMe PCIe Gen 5 (`BIWIN X570H PRO 1TB` con caché DRAM dedicada)**:
  - Sondeo nativo Win32 (`IOCTL_STORAGE_QUERY_PROPERTY`).
  - Carga GGUF por **`mmap` zero-copy + memoria CUDA *pinned* (DMA directo a VRAM)**.
  - **Caché persistente `BUKICT01` en NVMe (`C:\IA\Matick\motor\cache_buki\`)** para contextos de 1M–100M+ tokens: aprovecha la baja latencia aleatoria FTL y ráfagas de caché DRAM del SSD para recuperar 1,048,576 tokens en milisegundos.
  - **Streamer de doble búfer NVMe → Pinned RAM → VRAM** solapado con cómputo Tensor Core para modelos mayores a la VRAM disponible.

## Estructura
- `CMakeLists.txt`: compilación C++20 + CUDA SM 12.0 + Vulkan 1.3/1.4 (`buki-server.exe`).
- `include/buki.hpp` y `include/buki_nvme.hpp`: interfaces C++20 del motor y del subsistema NVMe `BUKICT01`.
- `src/buki_gguf.cpp`: cargador GGUF v3 zero-copy (`MapViewOfFile`).
- `src/buki_nvme.cpp`: detección NVMe Win32 (`IOCTL_STORAGE_QUERY_PROPERTY`) y mapeo `FILE_FLAG_RANDOM_ACCESS` / `MapViewOfFile` de caché `BUKICT01`.
- `src/buki_vulkan.cpp` + `shaders/buki_gru_coopmat.comp`: backend Vulkan Cooperative Matrix en Tensor Cores.
- `src/buki_cuda_tc.cu`: backend CUDA SM 12.0 Tensor Cores con kernel fusionado de puertas GRU y argmax en GPU.
- `..\buki_cpp.py`: runtime acelerado operativo hoy mismo en `C:\IA\Matick` con Vulkan 1.4 + CUDA SM 12.0 + NVMe `mmap`/DMA + caché persistente `BUKICT01` + streamer ping-pong.

## Compilación del binario nativo `buki-server.exe` (requiere VS C++ Build Tools + CMake + CUDA Toolkit + Vulkan SDK)
```powershell
cmake -S "C:\IA\Matick\motor\Buki.cpp" -B "C:\IA\Matick\motor\Buki.cpp\build" -DBUKI_ENABLE_VULKAN=ON -DBUKI_ENABLE_CUDA=ON
cmake --build "C:\IA\Matick\motor\Buki.cpp\build" --config Release
```
