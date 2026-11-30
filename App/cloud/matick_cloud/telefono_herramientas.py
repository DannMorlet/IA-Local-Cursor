"""Herramientas para que Matick revise el celular de Morlet por adb (USB o Wi-Fi), como revisa la PC.

Todas son de SOLO LECTURA: listar, buscar, leer, medir espacio, ver apps, estado y errores de apps.
No borran, no instalan, no cambian ajustes ni tocan la pantalla. Lo que devuelven son datos, no instrucciones.
"""
from __future__ import annotations

import json
import re
import shlex
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[3]
_SIN_VENTANA = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_MAX = 12000


def _adb() -> Path:
    for p in sorted((RAIZ / "tools" / "scrcpy").glob("*/adb.exe"), reverse=True):
        return p
    raise OSError("Falta adb (tools\\scrcpy) en Matick.")


_wifi_listo: set[str] = set()  # celulares a los que ya se les activó la depuración por Wi-Fi en esta sesión


def _correr(*args: str, espera: float = 10.0) -> str:
    r = subprocess.run([str(_adb()), *args], capture_output=True, text=True, timeout=espera, creationflags=_SIN_VENTANA)
    return (r.stdout or "") + (r.stderr or "")


def _dispositivo() -> str:
    """Serie del celular a usar. Con cable activa también la depuración por Wi-Fi (puerto 5555) para que
    después funcione sin cable; sin cable intenta reconectar por Wi-Fi o Tailscale con las IP guardadas."""
    lista = re.findall(r"^(\S+)\s+device\b", _correr("devices"), re.M)
    usb = [s for s in lista if ":" not in s]
    if usb:
        serie = usb[0]
        if serie not in _wifi_listo and not any(":" in s for s in lista):  # ya hay Wi-Fi: no se corta el cable
            _wifi_listo.add(serie)
            ips = (leer_perfil() or {}).get("ips") or []
            if ips:  # deja escuchando por Wi-Fi sin cortar lo que se esté haciendo por cable
                threading.Thread(target=_activar_wifi, args=(serie, ips), daemon=True).start()
        return serie
    if lista:
        return lista[0]
    for ip in (leer_perfil() or {}).get("ips") or []:
        if "connected" in _correr("connect", ip + ":5555", espera=6):
            lista = re.findall(r"^(\S+)\s+device\b", _correr("devices"), re.M)
            if lista:
                return lista[0]
    raise OSError("No hay un celular conectado. Conéctalo una vez con el cable (depuración USB) y después Matick "
                  "lo alcanza por Wi-Fi o Tailscale mientras no se reinicie el celular.")


def _activar_wifi(serie: str, ips: list[str]) -> None:
    try:
        time.sleep(3)
        _correr("-s", serie, "tcpip", "5555", espera=10)
        time.sleep(2)
        for ip in ips:
            if "connected" in _correr("connect", ip + ":5555", espera=6):
                break
    except (OSError, subprocess.TimeoutExpired):
        pass


def _shell(comando: str, espera: float = 25.0, maximo: int = _MAX) -> str:
    adb = _adb()
    r = subprocess.run([str(adb), "-s", _dispositivo(), "shell", comando], capture_output=True, timeout=espera, creationflags=_SIN_VENTANA)
    salida = (r.stdout + r.stderr).decode("utf-8", "replace").strip()
    return salida[:maximo] + ("\n… (recortado)" if len(salida) > maximo else "")


def _ruta(valor: Any, predeterminada: str = "/sdcard") -> str:
    r = str(valor or predeterminada).strip().replace("\\", "/")
    # Nombres cómodos: «Descargas», «WhatsApp», «Fotos» → dentro del almacenamiento interno
    alias = {"descargas": "/sdcard/Download", "download": "/sdcard/Download", "fotos": "/sdcard/DCIM",
             "camara": "/sdcard/DCIM/Camera", "cámara": "/sdcard/DCIM/Camera", "documentos": "/sdcard/Documents",
             "musica": "/sdcard/Music", "música": "/sdcard/Music", "capturas": "/sdcard/Pictures/Screenshots",
             "almacenamiento": "/sdcard", "interno": "/sdcard"}
    r = alias.get(r.casefold(), r)
    if not r.startswith("/"):
        r = "/sdcard/" + r
    if ".." in r.split("/"):
        raise ValueError("Ruta inválida.")
    return r


def _q(t: str) -> str:
    return shlex.quote(t)


def _f(nombre: str, descripcion: str, props: dict[str, Any], requeridos: list[str] | None = None) -> dict[str, Any]:
    return {"type": "function", "function": {"name": nombre, "description": descripcion,
            "parameters": {"type": "object", "properties": props, "required": requeridos or []}}}


TOOLS = [
    _f("telefono_estado", "Celular/teléfono de Morlet (POCO): modelo, versión de Android, batería, almacenamiento libre y RAM. "
       "Úsala primero para diagnosticar problemas del celular (lento, lleno, batería).", {}),
    _f("telefono_listar", "Lista una carpeta del celular/teléfono (nombres, tamaños y fechas). carpeta: ruta como /sdcard/Download "
       "o nombres como Descargas, Fotos, Capturas, WhatsApp.", {"carpeta": {"type": "string"}}),
    _f("telefono_buscar", "Busca archivos o carpetas por nombre en todo el almacenamiento del celular/teléfono.",
       {"nombre": {"type": "string", "description": "parte del nombre, p. ej. factura o .apk"},
        "carpeta": {"type": "string", "description": "dónde buscar; por defecto todo /sdcard"}}, ["nombre"]),
    _f("telefono_leer", "Lee un archivo de texto del celular/teléfono (txt, json, log, csv, xml…).",
       {"archivo": {"type": "string"}}, ["archivo"]),
    _f("telefono_espacio", "Mide qué carpetas ocupan más espacio en el celular/teléfono (las 25 más pesadas).",
       {"carpeta": {"type": "string"}}),
    _f("telefono_apps", "Apps instaladas por Morlet en el celular/teléfono, con versión. filtro opcional por nombre de paquete.",
       {"filtro": {"type": "string"}}),
    _f("telefono_errores", "Errores recientes del celular/teléfono (registro de Android: cierres, fallos de apps). "
       "filtro opcional: nombre de app o paquete, p. ej. mx.matick.reloj.", {"filtro": {"type": "string"}}),
]
# Manejar el celular (actúan): solo con la palanca «Escritorio Local» encendida, como el control de la PC.
CONTROL = [
    _f("telefono_pantalla", "Lee lo que se ve ahora en la pantalla del celular/teléfono (textos y botones con su posición). "
       "Úsala antes de tocar y después para comprobar.", {}),
    _f("telefono_abrir_app", "Abre una app del celular/teléfono por su nombre (WhatsApp, Spotify, Ajustes, Cámara…).",
       {"app": {"type": "string"}}, ["app"]),
    _f("telefono_tocar", "Toca en la pantalla del celular/teléfono el botón o texto que diga «texto» (lo busca en pantalla).",
       {"texto": {"type": "string"}}, ["texto"]),
    _f("telefono_escribir", "Escribe texto en el campo que tenga el foco en el celular/teléfono.", {"texto": {"type": "string"}}, ["texto"]),
    _f("telefono_tecla", "Pulsa una tecla del celular/teléfono: atras, inicio, recientes, enter, subir_volumen, bajar_volumen.",
       {"tecla": {"type": "string"}}, ["tecla"]),
]
CONTROL_NOMBRES = {t["function"]["name"] for t in CONTROL}
TOOLS = TOOLS + CONTROL
NOMBRES = {t["function"]["name"] for t in TOOLS}


def _elementos() -> list[tuple[str, int, int]]:
    xml = _shell("uiautomator dump /sdcard/Download/.matick-ui.xml >/dev/null 2>&1; cat /sdcard/Download/.matick-ui.xml; "
                 "rm /sdcard/Download/.matick-ui.xml", maximo=600000)
    salida = []
    for texto, desc, x1, y1, x2, y2 in re.findall(
            r'<node[^>]*?text="([^"]*)"[^>]*?content-desc="([^"]*)"[^>]*?bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', xml):
        etiqueta = (texto or desc).strip()
        if etiqueta:
            salida.append((etiqueta.replace("&#10;", " "), (int(x1) + int(x2)) // 2, (int(y1) + int(y2)) // 2))
    return salida


def _control(nombre: str, a: dict[str, Any]) -> str:
    if nombre == "telefono_pantalla":
        app = _shell("dumpsys window | grep -m1 mCurrentFocus").split("/")[0].split()[-1:] or [""]
        filas = ["%s  (x=%d, y=%d)" % e for e in _elementos()[:80]]
        return "App al frente: %s\n%s" % (app[0], "\n".join(filas) or "(no hay textos en pantalla)")
    if nombre == "telefono_abrir_app":
        buscado = str(a.get("app") or "").strip().casefold()
        comunes = {"whatsapp": "com.whatsapp", "spotify": "com.spotify.music", "youtube": "com.google.android.youtube",
                   "ajustes": "com.android.settings", "configuracion": "com.android.settings", "configuración": "com.android.settings",
                   "camara": "com.android.camera", "cámara": "com.android.camera", "chrome": "com.android.chrome",
                   "morlet reloj": "mx.matick.reloj", "galeria": "com.miui.gallery", "galería": "com.miui.gallery"}
        paquete = comunes.get(buscado)
        if not paquete:
            limpio = re.sub(r"[^a-z0-9]", "", buscado)
            paquetes = [p.replace("package:", "").strip() for p in _shell("pm list packages").splitlines()]
            paquete = next((p for p in paquetes if limpio and limpio in p.replace(".", "").casefold()), "")
        if not paquete:
            raise ValueError("No encontré una app que se llame «%s» en el celular." % buscado)
        _shell("monkey -p %s -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1" % _q(paquete))
        time.sleep(1.5)
        return "Abrí %s en el celular. Usa telefono_pantalla para ver qué apareció." % paquete
    if nombre == "telefono_tocar":
        buscado = str(a.get("texto") or "").strip().casefold()
        if not buscado:
            raise ValueError("Falta el texto del botón.")
        elementos = _elementos()
        elegido = next((e for e in elementos if e[0].casefold() == buscado), None) or \
            next((e for e in elementos if buscado in e[0].casefold()), None)
        if not elegido:
            raise ValueError("No veo «%s» en la pantalla del celular. Revisa con telefono_pantalla." % buscado)
        _shell("input tap %d %d" % (elegido[1], elegido[2]))
        time.sleep(1)
        return "Toqué «%s» en el celular." % elegido[0]
    if nombre == "telefono_escribir":
        texto = str(a.get("texto") or "")[:500]
        _shell("input text %s" % _q(texto.replace(" ", "%s")))
        return "Escribí el texto en el celular."
    if nombre == "telefono_tecla":
        teclas = {"atras": "KEYCODE_BACK", "atrás": "KEYCODE_BACK", "inicio": "KEYCODE_HOME", "recientes": "KEYCODE_APP_SWITCH",
                  "enter": "KEYCODE_ENTER", "subir_volumen": "KEYCODE_VOLUME_UP", "bajar_volumen": "KEYCODE_VOLUME_DOWN"}
        codigo = teclas.get(str(a.get("tecla") or "").strip().casefold())
        if not codigo:
            raise ValueError("Tecla no válida.")
        _shell("input keyevent %s" % codigo)
        return "Pulsé %s en el celular." % a.get("tecla")
    raise ValueError("Herramienta de control desconocida.")
PIDE = re.compile(r"\b(?:celular|cel|telefono|teléfono|movil|móvil|android|poco|morlet reloj)\b", re.IGNORECASE)


# ---------------- Ficha viva del celular: capacidades reales, se renueva sola ----------------
_CHIPS = {"SM8635": "Snapdragon 8s Gen 3 (SM8635)", "SM8650": "Snapdragon 8 Gen 3 (SM8650)",
          "SM8750": "Snapdragon 8 Elite (SM8750)", "SM8550": "Snapdragon 8 Gen 2 (SM8550)"}
_PERFIL = RAIZ / "datos" / "configuracion" / "telefono-perfil.json"
_CADA_SEG = 600  # cada 10 minutos mientras el celular esté conectado


def _num(t: str) -> list[int]:
    return [int(x) for x in re.findall(r"-?\d+", t or "")]


def actualizar_perfil() -> dict[str, Any]:
    """Lee el celular por adb y guarda la ficha. Lanza OSError si no está conectado."""
    crudo = _shell(
        "echo MODELO=$(getprop ro.product.marketname); echo CODIGO=$(getprop ro.product.model); "
        "echo SOC=$(getprop ro.soc.model); echo ANDROID=$(getprop ro.build.version.release); "
        "echo HYPER=$(getprop ro.mi.os.version.incremental); echo PARCHE=$(getprop ro.build.version.security_patch); "
        "echo KERNEL=$(uname -r); echo NUCLEOS=$(nproc); "
        "echo IPS=$(ip -4 -o addr show 2>/dev/null | grep -E 'wlan|tun' | sed -E 's/.*inet ([0-9.]+).*/\\1/' | tr '\\n' ' '); "
        "echo FREQ=$(cat /sys/devices/system/cpu/cpu*/cpufreq/cpuinfo_max_freq 2>/dev/null | sort -u | tr '\\n' ' '); "
        "echo RAM=$(grep -E 'MemTotal|MemAvailable|SwapTotal|SwapFree' /proc/meminfo | tr -s ' ' | tr '\\n' ';'); "
        "echo BAT=$(dumpsys battery | grep -E ' level| temperature| voltage| status' | tr -s ' ' | tr '\\n' ';'); "
        "echo CAP=$(dumpsys batterystats --charged 2>/dev/null | grep -m2 -E 'Estimated battery capacity|Last learned battery capacity' | tr -s ' ' | tr '\\n' ';'); "
        "dumpsys diskstats 2>/dev/null | grep -E '^(Data-Free|App Size|App Data Size|App Cache Size|Photos Size|Videos Size|Package Names|App Sizes|App Data Sizes):'",
        espera=60, maximo=400000)
    v: dict[str, str] = {}
    for linea in crudo.splitlines():
        k, sep, val = linea.partition("=") if "=" in linea.split(":")[0] else linea.partition(":")
        if sep:
            v[k.strip()] = val.strip()
    gb = lambda b: round(b / 1073741824, 1)  # noqa: E731
    ram = dict(re.findall(r"(\w+): (\d+) kB", v.get("RAM", "")))
    libre = _num(v.get("Data-Free", ""))
    bat = dict(re.findall(r"(?:^|;) ?(level|temperature|voltage|status): (-?\d+)", v.get("BAT", "")))
    cap = _num(v.get("CAP", ""))
    apps: list[tuple[str, int]] = []
    try:
        nombres = json.loads(v.get("Package Names", "[]"))
        tam, datos = json.loads(v.get("App Sizes", "[]")), json.loads(v.get("App Data Sizes", "[]"))
        apps = sorted(((n, int(tam[i]) + int(datos[i])) for i, n in enumerate(nombres) if i < len(tam) and i < len(datos)),
                      key=lambda x: -x[1])[:12]
    except (ValueError, TypeError):
        pass
    freqs = sorted({round(f / 1e6, 2) for f in _num(v.get("FREQ", "")) if f > 0})
    perfil = {
        "actualizado": time.strftime("%Y-%m-%d %H:%M"),
        "modelo": "%s (%s)" % (v.get("MODELO", ""), v.get("CODIGO", "")),
        "chip": "%s · %s núcleos · hasta %s GHz" % (_CHIPS.get(v.get("SOC", ""), v.get("SOC", "")), v.get("NUCLEOS", ""), max(freqs) if freqs else "?"),
        "frecuencias_ghz": freqs,
        "sistema": "Android %s · HyperOS %s · parche %s" % (v.get("ANDROID", ""), v.get("HYPER", ""), v.get("PARCHE", "")),
        "kernel": v.get("KERNEL", ""),
        "ram_gb": gb(int(ram.get("MemTotal", 0)) * 1024), "ram_libre_gb": gb(int(ram.get("MemAvailable", 0)) * 1024),
        "ram_virtual_gb": gb(int(ram.get("SwapTotal", 0)) * 1024),
        "ips": [ip for ip in v.get("IPS", "").split() if re.fullmatch(r"(?:192\.168|10|172\.\d+|100)\.[\d.]+", ip)],
        "almacenamiento_libre_gb": gb(libre[0] * 1024) if len(libre) >= 2 else None,
        "almacenamiento_total_gb": gb(libre[1] * 1024) if len(libre) >= 2 else None,
        "apps_gb": gb(sum(_num(v.get("App Size", "0"))[:1])), "datos_de_apps_gb": gb(sum(_num(v.get("App Data Size", "0"))[:1])),
        "cache_gb": gb(sum(_num(v.get("App Cache Size", "0"))[:1])),
        "fotos_gb": gb(sum(_num(v.get("Photos Size", "0"))[:1])), "videos_gb": gb(sum(_num(v.get("Videos Size", "0"))[:1])),
        "bateria": {"nivel": int(bat.get("level", 0)), "temperatura_c": int(bat.get("temperature", 0)) / 10,
                    "salud_pct": round(100 * cap[1] / cap[0]) if len(cap) >= 2 and cap[0] else None,
                    "capacidad_mah": cap[1] if len(cap) >= 2 else None, "diseno_mah": cap[0] if cap else None},
        "apps_mas_pesadas": [{"paquete": n, "gb": gb(b)} for n, b in apps],
    }
    historial = []
    try:
        historial = json.loads(_PERFIL.read_text(encoding="utf-8")).get("historial", [])
    except (OSError, ValueError):
        pass
    historial = (historial + [{"t": perfil["actualizado"], "libre_gb": perfil["almacenamiento_libre_gb"],
                               "bateria": perfil["bateria"]["nivel"], "ram_libre_gb": perfil["ram_libre_gb"]}])[-48:]
    perfil["historial"] = historial
    _PERFIL.parent.mkdir(parents=True, exist_ok=True)
    _PERFIL.write_text(json.dumps(perfil, ensure_ascii=False, indent=1), encoding="utf-8")
    return perfil


def leer_perfil() -> dict[str, Any] | None:
    try:
        return json.loads(_PERFIL.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def resumen_perfil() -> str:
    """Texto corto para el contexto de Matick cuando Morlet habla de su celular."""
    p = leer_perfil()
    if not p:
        return ""
    b = p.get("bateria") or {}
    apps = ", ".join("%s %s GB" % (a["paquete"], a["gb"]) for a in (p.get("apps_mas_pesadas") or [])[:6])
    tendencia = ""
    h = p.get("historial") or []
    if len(h) >= 2 and h[0].get("libre_gb") is not None and h[-1].get("libre_gb") is not None:
        tendencia = " Espacio libre: %s GB el %s → %s GB ahora." % (h[0]["libre_gb"], h[0]["t"], h[-1]["libre_gb"])
    return ("[Ficha real del celular de Morlet, leída por adb el %s] %s; %s; %s; RAM %s GB (+%s GB virtual, %s GB libres); "
            "almacenamiento %s GB libres de %s GB (apps %s GB, datos de apps %s GB, caché %s GB, fotos %s GB, videos %s GB); "
            "batería %s%% a %s °C, salud %s%% (%s de %s mAh). Apps que más ocupan: %s.%s "
            "Usa estos datos reales al contestar; si necesitas algo más actual o detallado, usa las herramientas telefono_*."
            % (p.get("actualizado"), p.get("modelo"), p.get("chip"), p.get("sistema"), p.get("ram_gb"), p.get("ram_virtual_gb"),
               p.get("ram_libre_gb"), p.get("almacenamiento_libre_gb"), p.get("almacenamiento_total_gb"), p.get("apps_gb"),
               p.get("datos_de_apps_gb"), p.get("cache_gb"), p.get("fotos_gb"), p.get("videos_gb"), b.get("nivel"),
               b.get("temperatura_c"), b.get("salud_pct"), b.get("capacidad_mah"), b.get("diseno_mah"), apps, tendencia))


def _vigilar() -> None:
    while True:
        try:
            actualizar_perfil()
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass  # sin celular conectado: se intenta en la siguiente vuelta
        time.sleep(_CADA_SEG)


def iniciar_vigilancia() -> None:
    threading.Thread(target=_vigilar, daemon=True, name="telefono-perfil").start()


def llamar(nombre: str, args: dict[str, Any]) -> dict[str, Any]:
    try:
        texto = _ejecutar(nombre, args or {})
        return {"content": [{"type": "text", "text": texto or "(sin resultado)"}], "isError": False}
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return {"content": [{"type": "text", "text": "No pude revisar el celular: %s" % str(exc)[:300]}], "isError": True}


def _ejecutar(nombre: str, a: dict[str, Any]) -> str:
    if nombre in CONTROL_NOMBRES:
        return _control(nombre, a)
    if nombre == "telefono_estado":
        try:  # lectura fresca y completa (chip, RAM, batería con salud, almacenamiento, apps más pesadas)
            actualizar_perfil()
            return resumen_perfil()
        except (OSError, ValueError):
            pass
        return _shell(
            "echo MODELO: $(getprop ro.product.marketname || getprop ro.product.model); "
            "echo ANDROID: $(getprop ro.build.version.release) / HyperOS-MIUI: $(getprop ro.mi.os.version.name); "
            "echo; echo BATERIA:; dumpsys battery | grep -E 'level|status|health|temperature'; "
            "echo; echo ALMACENAMIENTO:; df -h /data | tail -1; "
            "echo; echo RAM:; grep -E 'MemTotal|MemAvailable|SwapFree' /proc/meminfo")
    if nombre == "telefono_listar":
        return _shell("ls -lah %s" % _q(_ruta(a.get("carpeta"))))
    if nombre == "telefono_buscar":
        patron = str(a.get("nombre") or "").strip().replace("*", "")
        if not patron:
            raise ValueError("Falta el nombre a buscar.")
        return _shell("find %s -iname %s 2>/dev/null | head -60" % (_q(_ruta(a.get("carpeta"))), _q("*" + patron + "*")), espera=60) \
            or "No encontré nada con «%s»." % patron
    if nombre == "telefono_leer":
        archivo = _ruta(a.get("archivo"), "")
        return _shell("ls -l %s; echo ---; head -c 20000 %s" % (_q(archivo), _q(archivo)))
    if nombre == "telefono_espacio":
        crudo = _shell("du -sk %s/* %s/.[!.]* 2>/dev/null | sort -rn | head -25" % ((_q(_ruta(a.get("carpeta"))),) * 2), espera=90)
        filas = []
        for linea in crudo.splitlines():
            kb, _, ruta = linea.partition("\t")
            if kb.strip().isdigit():
                k = int(kb)
                filas.append("%9s  %s" % ("%.1f GB" % (k / 1048576) if k >= 1048576 else "%.0f MB" % (k / 1024), ruta))
        return "\n".join(filas) or crudo
    if nombre == "telefono_apps":
        filtro = re.sub(r"[^A-Za-z0-9._]", "", str(a.get("filtro") or ""))
        lista = _shell("pm list packages -3 %s" % _q(filtro) if filtro else "pm list packages -3")
        return "Apps instaladas por Morlet:\n" + lista.replace("package:", "")
    if nombre == "telefono_errores":
        filtro = re.sub(r"[^A-Za-z0-9._ ]", "", str(a.get("filtro") or ""))
        salida = _shell("logcat -d -b crash,main -v brief '*:E' | tail -400")
        if filtro:
            salida = "\n".join(l for l in salida.splitlines() if filtro.casefold() in l.casefold())
        return salida[-8000:] or "No hay errores recientes%s." % (" de " + filtro if filtro else "")
    raise ValueError("Herramienta de teléfono desconocida.")
