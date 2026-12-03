#include "buki_nvme.hpp"

#include <cstring>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winioctl.h>
#endif

namespace buki {

namespace {
inline size_t alinear64(size_t n) {
    return ((n + 63u) / 64u) * 64u;
}
} // namespace

NvmeCaps consultar_nvme(const std::string& ruta_referencia) {
    NvmeCaps caps{};
    std::string unidad = "C:";
    if (ruta_referencia.size() >= 2 && ruta_referencia[1] == ':') {
        unidad = ruta_referencia.substr(0, 2);
    }
    caps.unidad = unidad;

#ifdef _WIN32
    std::wstring dev_path = L"\\\\.\\" + std::wstring(unidad.begin(), unidad.end());
    HANDLE h = CreateFileW(dev_path.c_str(), 0, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_EXISTING, 0, nullptr);
    if (h == INVALID_HANDLE_VALUE) {
        return caps;
    }

    STORAGE_PROPERTY_QUERY q{};
    q.PropertyId = StorageDeviceProperty;
    q.QueryType = PropertyStandardQuery;
    uint8_t buf[1024]{};
    DWORD ret = 0;

    if (DeviceIoControl(h, IOCTL_STORAGE_QUERY_PROPERTY, &q, sizeof(q), buf, sizeof(buf), &ret, nullptr) &&
        ret >= sizeof(STORAGE_DEVICE_DESCRIPTOR)) {
        const auto* desc = reinterpret_cast<const STORAGE_DEVICE_DESCRIPTOR*>(buf);
        auto cstr_at = [&](DWORD off) -> std::string {
            if (off == 0 || off >= ret) return {};
            const char* p = reinterpret_cast<const char*>(buf + off);
            std::string s(p);
            while (!s.empty() && (s.back() == ' ' || s.back() == '\t')) s.pop_back();
            return s;
        };
        std::string vend = cstr_at(desc->VendorIdOffset);
        std::string prod = cstr_at(desc->ProductIdOffset);
        caps.modelo = (!vend.empty() && prod.find(vend) == std::string::npos) ? (vend + " " + prod) : prod;
        caps.firmware = cstr_at(desc->ProductRevisionOffset);
        caps.es_nvme = (desc->BusType == BusTypeNvme);
        caps.bus_tipo = caps.es_nvme ? "NVMe" : ("Bus(" + std::to_string(static_cast<int>(desc->BusType)) + ")");
        caps.disponible = true;
    }

    STORAGE_PROPERTY_QUERY q_wc{};
    q_wc.PropertyId = StorageDeviceWriteCacheProperty;
    q_wc.QueryType = PropertyStandardQuery;
    STORAGE_WRITE_CACHE_PROPERTY wc{};
    DWORD ret_wc = 0;
    if (DeviceIoControl(h, IOCTL_STORAGE_QUERY_PROPERTY, &q_wc, sizeof(q_wc), &wc, sizeof(wc), &ret_wc, nullptr) &&
        ret_wc >= sizeof(STORAGE_WRITE_CACHE_PROPERTY)) {
        caps.cache_escritura_hardware =
            (wc.WriteCacheEnabled == WriteCacheEnabled) || (wc.WriteCacheType == WriteCacheTypeWriteBack);
    }

    CloseHandle(h);
#endif
    return caps;
}

bool abrir_cache_ctx_mmap(const std::string& ruta_buki_ctx, VistaCacheCtx& out, std::string& error) {
    cerrar_cache_ctx_mmap(out);
#ifdef _WIN32
    HANDLE hf = CreateFileA(
        ruta_buki_ctx.c_str(),
        GENERIC_READ,
        FILE_SHARE_READ,
        nullptr,
        OPEN_EXISTING,
        FILE_ATTRIBUTE_NORMAL | FILE_FLAG_RANDOM_ACCESS,
        nullptr);
    if (hf == INVALID_HANDLE_VALUE) {
        error = "No se pudo abrir caché NVMe BUKICT01: " + ruta_buki_ctx;
        return false;
    }
    LARGE_INTEGER sz{};
    if (!GetFileSizeEx(hf, &sz) || sz.QuadPart < static_cast<LONGLONG>(sizeof(BukiCtxHeader))) {
        CloseHandle(hf);
        error = "Archivo caché NVMe truncado.";
        return false;
    }
    HANDLE hm = CreateFileMappingA(hf, nullptr, PAGE_READONLY, 0, 0, nullptr);
    if (!hm) {
        CloseHandle(hf);
        error = "CreateFileMapping falló para caché NVMe.";
        return false;
    }
    const auto* base = static_cast<const uint8_t*>(MapViewOfFile(hm, FILE_MAP_READ, 0, 0, 0));
    if (!base) {
        CloseHandle(hm);
        CloseHandle(hf);
        error = "MapViewOfFile falló para caché NVMe.";
        return false;
    }

    BukiCtxHeader hdr{};
    std::memcpy(&hdr, base, sizeof(BukiCtxHeader));
    if (std::memcmp(hdr.magic, "BUKICT01", 8) != 0 || hdr.version != 1) {
        UnmapViewOfFile(base);
        CloseHandle(hm);
        CloseHandle(hf);
        error = "Encabezado mágico inválido en caché NVMe BUKICT01.";
        return false;
    }

    const size_t file_size = static_cast<size_t>(sz.QuadPart);
    const size_t off_mat = sizeof(BukiCtxHeader);
    const size_t mat_bytes = static_cast<size_t>(hdr.n_bloques) * hdr.hidden_size * sizeof(uint16_t);
    const size_t off_h = alinear64(off_mat + mat_bytes);
    const size_t h_bytes = static_cast<size_t>(hdr.num_layers) * hdr.hidden_size * sizeof(uint16_t);
    const size_t off_raw = alinear64(off_h + h_bytes);
    if (off_raw + static_cast<size_t>(hdr.n_bytes_raw) > file_size) {
        UnmapViewOfFile(base);
        CloseHandle(hm);
        CloseHandle(hf);
        error = "Caché NVMe BUKICT01 inconsistente en tamaño.";
        return false;
    }

    out.hdr = hdr;
    out.base = base;
    out.file_size = file_size;
    out.mat_bloques_fp16 = reinterpret_cast<const uint16_t*>(base + off_mat);
    out.h_final_fp16 = reinterpret_cast<const uint16_t*>(base + off_h);
    out.raw_utf8 = base + off_raw;
    out.win_file = hf;
    out.win_map = hm;
    return true;
#else
    error = "abrir_cache_ctx_mmap implementado para Windows Win32.";
    return false;
#endif
}

void cerrar_cache_ctx_mmap(VistaCacheCtx& v) {
#ifdef _WIN32
    if (v.base) UnmapViewOfFile(v.base);
    if (v.win_map) CloseHandle(static_cast<HANDLE>(v.win_map));
    if (v.win_file) CloseHandle(static_cast<HANDLE>(v.win_file));
#endif
    v = VistaCacheCtx{};
}

} // namespace buki
