"""Captura rápida de la pantalla con DXGI Desktop Duplication (la que usan OBS y Steam), solo con ctypes.

GDI (Pillow ImageGrab) se queda en ~50 capturas/s en esta PC; DXGI entrega cada cuadro que pinta Windows
(hasta la frecuencia del monitor) y solo cuando algo cambia. Si DXGI no está disponible, quien llama usa GDI.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

HRESULT = ctypes.c_long


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]

    def __init__(self, texto: str):
        super().__init__()
        p = texto.split("-")
        self.Data1, self.Data2, self.Data3 = int(p[0], 16), int(p[1], 16), int(p[2], 16)
        resto = bytes.fromhex(p[3] + p[4])
        for i in range(8):
            self.Data4[i] = resto[i]


IID_IDXGIDevice = GUID("54ec77fa-1377-44e6-8c32-88fd5f44c84c")
IID_IDXGIOutput1 = GUID("00cddea8-939b-4b83-a340-a685226666cc")
IID_ID3D11Texture2D = GUID("6f15aaf2-d208-4e89-9ab4-489535d34f9c")
DXGI_ERROR_WAIT_TIMEOUT = -2005270489   # 0x887A0027
DXGI_ERROR_ACCESS_LOST = -2005270490    # 0x887A0026


class D3D11_TEXTURE2D_DESC(ctypes.Structure):
    _fields_ = [("Width", wintypes.UINT), ("Height", wintypes.UINT), ("MipLevels", wintypes.UINT), ("ArraySize", wintypes.UINT),
                ("Format", wintypes.UINT), ("SampleCount", wintypes.UINT), ("SampleQuality", wintypes.UINT),
                ("Usage", wintypes.UINT), ("BindFlags", wintypes.UINT), ("CPUAccessFlags", wintypes.UINT), ("MiscFlags", wintypes.UINT)]


class D3D11_MAPPED_SUBRESOURCE(ctypes.Structure):
    _fields_ = [("pData", ctypes.c_void_p), ("RowPitch", wintypes.UINT), ("DepthPitch", wintypes.UINT)]


class DXGI_OUTPUT_DESC(ctypes.Structure):
    _fields_ = [("DeviceName", wintypes.WCHAR * 32), ("DesktopCoordinates", wintypes.RECT), ("AttachedToDesktop", wintypes.BOOL),
                ("Rotation", wintypes.UINT), ("Monitor", wintypes.HANDLE)]


def _metodo(ptr: ctypes.c_void_p, indice: int, *tipos):
    vtabla = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    return ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, *tipos)(vtabla[indice])


def _soltar(ptr: ctypes.c_void_p | None) -> None:
    if ptr and ptr.value:
        ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(
            ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0][2])(ptr)


def _ok(hr: int, que: str) -> None:
    if hr < 0:
        raise OSError("%s falló (0x%08X)" % (que, hr & 0xFFFFFFFF))


class CapturaDXGI:
    """Uso: cap = CapturaDXGI(); img = cap.cuadro(espera_ms) → PIL.Image RGB o None si no cambió nada."""

    def __init__(self, monitor: int = 0):
        self.monitor = monitor
        self.disp = self.ctx = self.dup = self.staging = None
        self.ancho = self.alto = 0
        self._abrir()

    def _abrir(self) -> None:
        self.cerrar()
        d3d11 = ctypes.windll.d3d11
        disp, ctx, nivel = ctypes.c_void_p(), ctypes.c_void_p(), wintypes.UINT()
        _ok(d3d11.D3D11CreateDevice(None, 1, None, 0x20, None, 0, 7, ctypes.byref(disp), ctypes.byref(nivel), ctypes.byref(ctx)),
            "D3D11CreateDevice")
        self.disp, self.ctx = disp, ctx
        dxgi_disp, adaptador, salida, salida1, dup = (ctypes.c_void_p() for _ in range(5))
        try:
            _ok(_metodo(disp, 0, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))(disp, ctypes.byref(IID_IDXGIDevice), ctypes.byref(dxgi_disp)), "IDXGIDevice")
            _ok(_metodo(dxgi_disp, 7, ctypes.POINTER(ctypes.c_void_p))(dxgi_disp, ctypes.byref(adaptador)), "GetAdapter")
            _ok(_metodo(adaptador, 7, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p))(adaptador, self.monitor, ctypes.byref(salida)), "EnumOutputs")
            desc = DXGI_OUTPUT_DESC()
            _ok(_metodo(salida, 7, ctypes.POINTER(DXGI_OUTPUT_DESC))(salida, ctypes.byref(desc)), "GetDesc")
            r = desc.DesktopCoordinates
            self.ancho, self.alto = r.right - r.left, r.bottom - r.top
            _ok(_metodo(salida, 0, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))(salida, ctypes.byref(IID_IDXGIOutput1), ctypes.byref(salida1)), "IDXGIOutput1")
            _ok(_metodo(salida1, 22, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(salida1, disp, ctypes.byref(dup)), "DuplicateOutput")
            self.dup = dup
            tdesc = D3D11_TEXTURE2D_DESC(self.ancho, self.alto, 1, 1, 87, 1, 0, 3, 0, 0x20000, 0)  # BGRA, STAGING, lectura CPU
            staging = ctypes.c_void_p()
            _ok(_metodo(disp, 5, ctypes.POINTER(D3D11_TEXTURE2D_DESC), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                disp, ctypes.byref(tdesc), None, ctypes.byref(staging)), "CreateTexture2D")
            self.staging = staging
        finally:
            for p in (dxgi_disp, adaptador, salida, salida1):
                _soltar(p)

    def cuadro(self, espera_ms: int = 50):
        """Siguiente cuadro como PIL.Image (RGB). None si la pantalla no cambió en [espera_ms]."""
        crudo = self.cuadro_crudo(espera_ms)
        return None if crudo is None else self.imagen(crudo)

    def imagen(self, crudo, tam: tuple[int, int] | None = None):
        """Convierte (bytes BGRA, pitch, ancho, alto) a RGB; con [tam] reduce primero (más rápido). Seguro en otros hilos."""
        from PIL import Image
        datos, pitch, ancho, alto = crudo
        img = Image.frombuffer("RGBX", (ancho, alto), datos, "raw", "RGBX", pitch, 1)  # canales B,G,R,X sin copiar
        if tam and (tam[0] < ancho or tam[1] < alto):
            factor = min(ancho // max(1, tam[0]), alto // max(1, tam[1]))
            if factor >= 2:
                img = img.reduce(factor)
            img = img.resize(tam, Image.BILINEAR)
        b, g, r, _ = img.split()
        return Image.merge("RGB", (r, g, b))

    def cuadro_crudo(self, espera_ms: int = 50):
        """Siguiente cuadro sin convertir: (bytes BGRA, pitch, ancho, alto). None si no cambió. Rápido (~2 ms)."""
        info = (ctypes.c_ubyte * 64)()
        recurso = ctypes.c_void_p()
        hr = _metodo(self.dup, 8, wintypes.UINT, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
            self.dup, espera_ms, ctypes.cast(info, ctypes.c_void_p), ctypes.byref(recurso))
        if hr == DXGI_ERROR_WAIT_TIMEOUT:
            return None
        if hr == DXGI_ERROR_ACCESS_LOST:  # cambió la resolución o entró UAC: se reabre
            self._abrir()
            return None
        _ok(hr, "AcquireNextFrame")
        if int.from_bytes(bytes(info[0:8]), "little", signed=True) == 0:
            # Solo se movió el mouse (o es el primer cuadro, que viene negro): no hay imagen nueva
            _soltar(recurso)
            _metodo(self.dup, 14)(self.dup)
            return None
        tex = ctypes.c_void_p()
        try:
            _ok(_metodo(recurso, 0, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))(recurso, ctypes.byref(IID_ID3D11Texture2D), ctypes.byref(tex)), "Texture2D")
            ctypes.WINFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(
                ctypes.cast(self.ctx, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0][47])(self.ctx, self.staging, tex)  # CopyResource
        finally:
            _soltar(tex)
            _soltar(recurso)
            _metodo(self.dup, 14)(self.dup)  # ReleaseFrame
        mapa = D3D11_MAPPED_SUBRESOURCE()
        _ok(_metodo(self.ctx, 14, ctypes.c_void_p, wintypes.UINT, wintypes.UINT, wintypes.UINT, ctypes.POINTER(D3D11_MAPPED_SUBRESOURCE))(
            self.ctx, self.staging, 0, 1, 0, ctypes.byref(mapa)), "Map")
        try:
            datos = ctypes.string_at(mapa.pData, mapa.RowPitch * self.alto)
        finally:
            ctypes.WINFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT)(
                ctypes.cast(self.ctx, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0][15])(self.ctx, self.staging, 0)  # Unmap
        return datos, mapa.RowPitch, self.ancho, self.alto

    def cerrar(self) -> None:
        for nombre in ("staging", "dup", "ctx", "disp"):
            _soltar(getattr(self, nombre, None))
            setattr(self, nombre, None)
