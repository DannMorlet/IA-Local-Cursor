// Buki.cpp — Backend CUDA SM 12.0 Blackwell Tensor Cores (cuBLASLt FP16/BF16 + Kernel Fusionado GRU + CUDA Graphs)
#include "buki.hpp"

#include <cuda_fp16.h>
#include <cuda_runtime.h>
#include <cublas_v2.h>

#include <chrono>
#include <cmath>
#include <vector>

namespace buki {

namespace {

// Kernel fusionado de las 3 compuertas GRU (r, z, n) + actualización de estado h' en 1 sola pasada de memoria
__global__ void kernel_gru_gates_fp16(
    const __half* __restrict__ gi,      // [B, 3*H] resultado Tensor Core W_ih * x + b_ih
    const __half* __restrict__ gh,      // [B, 3*H] resultado Tensor Core W_hh * h + b_hh
    const __half* __restrict__ h_prev,  // [B, H]
    __half* __restrict__ h_next,        // [B, H]
    int B,
    int H
) {
    int idx = blockIdx.x * blockDim.x + threadIdx.x;
    int total = B * H;
    if (idx >= total) return;
    int b = idx / H;
    int j = idx % H;
    int base = b * (3 * H);

    float ir = __half2float(gi[base + j]);
    float iz = __half2float(gi[base + H + j]);
    float in_ = __half2float(gi[base + 2 * H + j]);

    float hr = __half2float(gh[base + j]);
    float hz = __half2float(gh[base + H + j]);
    float hn = __half2float(gh[base + 2 * H + j]);

    float r = 1.0f / (1.0f + expf(-(ir + hr)));
    float z = 1.0f / (1.0f + expf(-(iz + hz)));
    float n = tanhf(in_ + r * hn);
    float hp = __half2float(h_prev[idx]);
    float h = (1.0f - z) * n + z * hp;
    h_next[idx] = __float2half(h);
}

// Kernel argmax rápido en GPU sobre vocabulario de 258 bytes (1 bloque por secuencia)
__global__ void kernel_argmax_258_fp16(
    const __half* __restrict__ logits, // [B, 258]
    int32_t* __restrict__ tokens_out,  // [B]
    int B
) {
    int b = blockIdx.x;
    if (b >= B) return;
    const __half* row = logits + b * 258;
    float best_val = -1e30f;
    int best_idx = 0;
    for (int i = threadIdx.x; i < 258; i += blockDim.x) {
        float v = __half2float(row[i]);
        if (v > best_val) {
            best_val = v;
            best_idx = i;
        }
    }
    __shared__ float s_val[32];
    __shared__ int s_idx[32];
    if (threadIdx.x < 32) {
        s_val[threadIdx.x] = best_val;
        s_idx[threadIdx.x] = best_idx;
    }
    __syncthreads();
    if (threadIdx.x == 0) {
        float bv = s_val[0];
        int bi = s_idx[0];
        for (int k = 1; k < 32; ++k) {
            if (s_val[k] > bv) {
                bv = s_val[k];
                bi = s_idx[k];
            }
        }
        tokens_out[b] = bi;
    }
}

} // namespace

CudaCaps consultar_cuda() {
    CudaCaps caps{};
    int count = 0;
    if (cudaGetDeviceCount(&count) != cudaSuccess || count <= 0) {
        return caps;
    }
    cudaDeviceProp prop{};
    if (cudaGetDeviceProperties(&prop, 0) != cudaSuccess) {
        return caps;
    }
    caps.disponible = true;
    caps.gpu_nombre = prop.name;
    caps.sm_major = prop.major;
    caps.sm_minor = prop.minor;
    caps.multiprocessors = prop.multiProcessorCount;
    caps.vram_total_mb = static_cast<double>(prop.totalGlobalMem) / (1024.0 * 1024.0);
    caps.cuda_graphs = prop.major >= 7;
    caps.tensor_cores_fp16 = prop.major >= 7;
    return caps;
}

} // namespace buki
