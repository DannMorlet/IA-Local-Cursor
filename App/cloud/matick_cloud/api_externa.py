"""API externa de Matick (127.0.0.1): clave fija, origen de cada petición, streaming SSE,
formato compatible con OpenAI y la voz/globo de Mini Clare.

Todo sigue local: el servidor solo escucha en 127.0.0.1 y la clave vive en datos/configuracion.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import envivo

ORIGENES = {"windows-dx12": "Matick (app)", "matick-studio-lm": "Matick", "api-local": "API externa",
            "matick-chat": "Matick Chat", "matick-codex": "Matick Codex", "matick-reloj": "Matick Reloj",
            "chatgpt": "ChatGPT", "alexa": "Alexa", "muse": "Muse (Meta)", "discord": "Discord"}


def nombre_origen(actor: str) -> str:
    return ORIGENES.get(actor, actor or "desconocido")


def _detectar_cliente_externo(headers: Any = None, data: dict[str, Any] | None = None) -> str:
    """Identifica el programa cliente que llama a la API local (DeepSeek Harness, Hermes, OpenJarvis, etc.)."""
    cabeceras = headers if headers is not None else {}
    obtener = cabeceras.get if hasattr(cabeceras, "get") else (lambda *_a, **_k: "")
    for clave_h in ("X-Matick-Client", "X-Title", "X-App-Name"):
        val = str(obtener(clave_h, "") or "").strip()
        if val:
            limpio = re.sub(r"[\r\n\t]+", " ", val)[:48].strip()
            if limpio:
                return limpio
    ua = str(obtener("User-Agent", "") or "")
    ref = str(obtener("HTTP-Referer", "") or obtener("Referer", "") or "")
    pistas = (ua + " " + ref).lower()
    if any(k in pistas for k in ("deepseek", "dsh-", "dsh/", "cordis", "pi-ai")):
        return "DeepSeek Harness"
    if "hermes" in pistas:
        return "Hermes"
    if "openjarvis" in pistas:
        return "OpenJarvis"
    if "continue" in pistas:
        return "Continue"
    if "cursor" in pistas:
        return "Cursor"
    if "cline" in pistas or "roo-code" in pistas:
        return "Cline"
    if "openai" in pistas and "python" in pistas:
        pass
    msgs = (data or {}).get("messages") if isinstance(data, dict) else None
    if isinstance(msgs, list):
        muestra_sys = []
        for m in msgs[:3]:
            if isinstance(m, dict) and m.get("role") in ("system", "developer"):
                c = m.get("content")
                if isinstance(c, str):
                    muestra_sys.append(c[:1500])
                elif isinstance(c, list):
                    for p in c[:4]:
                        if isinstance(p, dict) and isinstance(p.get("text"), str):
                            muestra_sys.append(p["text"][:800])
        texto_sys = " ".join(muestra_sys).lower()
        if "deepseek harness" in texto_sys or "dsh" in texto_sys and "harness" in texto_sys:
            return "DeepSeek Harness"
        if "hermes agent" in texto_sys or "hermes-agent" in texto_sys:
            return "Hermes"
        if "openjarvis" in texto_sys:
            return "OpenJarvis"
    return ""


def origen_peticion(
    actor: str,
    headers: Any = None,
    extra_origen: str = "",
    data: dict[str, Any] | None = None,
    forzar_api_openai: bool = False,
) -> str:
    """Construye la etiqueta de origen para «En vivo» y la pestaña «Mascota / API»."""
    base = nombre_origen(actor)
    extra = str(extra_origen or "").strip()
    if not extra and (forzar_api_openai or actor not in ("windows-dx12", "matick-studio-lm")):
        extra = _detectar_cliente_externo(headers, data)
    if not extra and forzar_api_openai and actor in ("windows-dx12", "matick-studio-lm"):
        extra = "API OpenAI"
    if extra and extra.casefold() != base.casefold():
        return f"{base} · {extra}"
    return base


def _texto_contenido_openai(contenido: Any) -> str:
    """Resume un campo content OpenAI (str o lista multimodal) a texto plano legible."""
    if isinstance(contenido, str):
        return contenido.strip()
    if isinstance(contenido, list):
        textos: list[str] = []
        imagenes = 0
        for p in contenido:
            if not isinstance(p, dict):
                continue
            tipo = p.get("type")
            if tipo in ("text", "input_text") and isinstance(p.get("text"), str) and p["text"].strip():
                textos.append(p["text"].strip())
            elif tipo in ("image_url", "input_image"):
                imagenes += 1
        unido = "\n".join(textos).strip()
        if imagenes:
            etiqueta = f"[+{imagenes} imagen{'es' if imagenes > 1 else ''}]"
            return f"{unido} {etiqueta}".strip() if unido else etiqueta
        return unido
    return ""


def ultimo_mensaje_openai(messages: Any) -> str:
    """Extrae el texto del último turno recibido en /v1/chat/completions para mostrarlo en Mascota / API."""
    if not isinstance(messages, list) or not messages:
        return ""
    ultimo_rol = str((messages[-1] if isinstance(messages[-1], dict) else {}).get("role") or "")
    ultimo_usuario = ""
    for m in reversed(messages):
        if isinstance(m, dict) and m.get("role") == "user":
            txt = _texto_contenido_openai(m.get("content"))
            if txt:
                ultimo_usuario = txt
                break
    if ultimo_rol == "tool":
        herr = str((messages[-1] if isinstance(messages[-1], dict) else {}).get("name") or "").strip()
        res_tool = _texto_contenido_openai((messages[-1] if isinstance(messages[-1], dict) else {}).get("content"))
        prefijo = f"[Continuación tras herramienta «{herr}»]" if herr else "[Continuación tras herramienta]"
        if ultimo_usuario:
            resumen_u = ultimo_usuario[:300]
            return f"{prefijo} {resumen_u}"
        return f"{prefijo} {res_tool[:300]}".strip()
    if ultimo_usuario:
        return ultimo_usuario[:4000]
    for m in reversed(messages):
        if isinstance(m, dict):
            txt = _texto_contenido_openai(m.get("content"))
            if txt:
                return txt[:4000]
    return ""


class AcumuladorSSEOpenAI:
    """Acumula en paralelo contenido, razonamiento y tool_calls de un stream SSE OpenAI sin alterar el flujo."""

    def __init__(self) -> None:
        self._buf = ""
        self._contenido: list[str] = []
        self._razonamiento: list[str] = []
        self._tools: dict[int, dict[str, str]] = {}
        self.usage: dict[str, Any] = {}

    def alimentar(self, chunk: bytes) -> None:
        if not chunk:
            return
        try:
            self._buf += chunk.decode("utf-8", "replace")
            while "\n" in self._buf:
                linea, self._buf = self._buf.split("\n", 1)
                self._procesar_linea(linea)
        except Exception:  # noqa: BLE001 - nunca puede afectar el passthrough al cliente
            pass

    def cerrar(self) -> None:
        if self._buf.strip():
            try:
                self._procesar_linea(self._buf)
            except Exception:  # noqa: BLE001
                pass
            self._buf = ""

    def _procesar_linea(self, linea: str) -> None:
        s = linea.strip()
        if not s.startswith("data:"):
            return
        cuerpo = s[5:].strip()
        if not cuerpo or cuerpo == "[DONE]":
            return
        try:
            obj = json.loads(cuerpo)
        except ValueError:
            return
        if not isinstance(obj, dict):
            return
        if isinstance(obj.get("usage"), dict):
            self.usage = dict(obj["usage"])
        choices = obj.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            return
        delta = choices[0].get("delta")
        if not isinstance(delta, dict):
            return
        txt = delta.get("content")
        if isinstance(txt, str) and txt:
            self._contenido.append(txt)
        raz = delta.get("reasoning_content")
        if not isinstance(raz, str) or not raz:
            raz = delta.get("reasoning")
        if isinstance(raz, str) and raz:
            self._razonamiento.append(raz)
        tcs = delta.get("tool_calls")
        if isinstance(tcs, list):
            for tc in tcs:
                if not isinstance(tc, dict):
                    continue
                idx = int(tc.get("index", 0) or 0)
                reg = self._tools.setdefault(idx, {"name": "", "arguments": ""})
                fn = tc.get("function")
                if isinstance(fn, dict):
                    if isinstance(fn.get("name"), str) and fn["name"]:
                        reg["name"] += fn["name"]
                    if isinstance(fn.get("arguments"), str) and fn["arguments"]:
                        reg["arguments"] += fn["arguments"]

    def resumen(self) -> dict[str, Any]:
        self.cerrar()
        tools = [self._tools[k] for k in sorted(self._tools)]
        return {
            "content": "".join(self._contenido).strip(),
            "reasoning": "".join(self._razonamiento).strip(),
            "tool_calls": tools,
            "usage": self.usage,
        }


def extraer_respuesta_openai_json(raw: bytes) -> dict[str, Any]:
    """Extrae contenido, razonamiento, tool_calls y usage de una respuesta JSON /v1/chat/completions."""
    vacio: dict[str, Any] = {"content": "", "reasoning": "", "tool_calls": [], "usage": {}}
    if not raw:
        return vacio
    try:
        obj = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return vacio
    if not isinstance(obj, dict):
        return vacio
    choices = obj.get("choices")
    msg = choices[0].get("message") if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    if not isinstance(msg, dict):
        msg = {}
    tools: list[dict[str, str]] = []
    for tc in msg.get("tool_calls") or []:
        if not isinstance(tc, dict):
            continue
        fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
        tools.append({
            "name": str(fn.get("name") or ""),
            "arguments": str(fn.get("arguments") or ""),
        })
    raz = msg.get("reasoning_content")
    if not isinstance(raz, str) or not raz:
        raz = msg.get("reasoning") if isinstance(msg.get("reasoning"), str) else ""
    return {
        "content": _texto_contenido_openai(msg.get("content")),
        "reasoning": str(raz or "").strip(),
        "tool_calls": tools,
        "usage": obj.get("usage") if isinstance(obj.get("usage"), dict) else {},
    }


def clave(data_root: Path, regenerar: bool = False) -> str:
    """Clave fija de la API local para programas externos: sobrevive a los reinicios de Matick."""
    path = Path(data_root) / "configuracion" / "api-local.json"
    if not regenerar:
        try:
            valor = json.loads(path.read_text(encoding="utf-8")).get("token", "")
            if isinstance(valor, str) and len(valor) >= 32:
                return valor
        except (OSError, ValueError, AttributeError):
            pass
    valor = "matick-" + secrets.token_hex(24)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps({"token": valor, "creada": datetime.now(timezone.utc).isoformat()}, indent=2) + "\n",
                    encoding="utf-8")
    os.replace(temp, path)
    return valor


def clave_muse(data_root: Path, regenerar: bool = False) -> str:
    """Clave independiente de Muse: solo autentica el conector de chat acotado."""
    path = Path(data_root) / "configuracion" / "api-muse.json"
    if not regenerar:
        try:
            valor = json.loads(path.read_text(encoding="utf-8")).get("token", "")
            if isinstance(valor, str) and len(valor) >= 32:
                return valor
        except (OSError, ValueError, AttributeError):
            pass
    valor = "matick-muse-" + secrets.token_hex(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps({"token": valor, "creada": datetime.now(timezone.utc).isoformat()}, indent=2) + "\n",
                    encoding="utf-8")
    os.replace(temp, path)
    return valor


# ------------------------------------------------------------------ Mini Clare
_ES_META_OPCION_MASCOTA = re.compile(
    r"^(?:esperar\s+(?:la|tu)\s+siguiente|mantener\s+la\s+actitud|seguir\s+atent[oa]|"
    r"preparar\s+respuesta|atender\s+(?:al|a\s+mi)\s+lord|escribir\s+otra\s+respuesta)\b",
    re.IGNORECASE,
)


def mini_clare_memoria_leer(data_root: Path, max_turnos: int = 6) -> list[dict[str, str]]:
    """Lee los últimos turnos breves de Mini Clare para mantener memoria entre globos y panel web."""
    ruta = Path(data_root) / "memoria" / "mini-clare-chat.json"
    try:
        crudo = json.loads(ruta.read_text(encoding="utf-8"))
        if not isinstance(crudo, list):
            return []
    except (OSError, ValueError):
        return []
    salida: list[dict[str, str]] = []
    for item in crudo[-(max_turnos * 2):]:
        if not isinstance(item, dict):
            continue
        rol = item.get("role")
        txt = str(item.get("content") or "").strip()
        if rol in ("user", "assistant") and txt:
            salida.append({"role": rol, "content": txt[:1500]})
    while salida and salida[0]["role"] != "user":
        salida.pop(0)
    return salida


def mini_clare_memoria_guardar(data_root: Path, usuario: str, asistente: str, max_turnos: int = 8) -> None:
    """Guarda el intercambio limpio de Mini Clare en datos/memoria/mini-clare-chat.json."""
    u = str(usuario or "").strip()[:1500]
    a, _ = texto_para_mascota(str(asistente or ""))
    a = (a or str(asistente or "").strip())[:1500]
    if not u or not a:
        return
    ruta = Path(data_root) / "memoria" / "mini-clare-chat.json"
    historial = mini_clare_memoria_leer(data_root, max_turnos=max_turnos)
    historial.extend([{"role": "user", "content": u}, {"role": "assistant", "content": a}])
    historial = historial[-(max_turnos * 2):]
    try:
        ruta.parent.mkdir(parents=True, exist_ok=True)
        tmp = ruta.with_suffix(".tmp")
        tmp.write_text(json.dumps(historial, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, ruta)
    except OSError:
        pass


def texto_para_mascota(texto: str) -> tuple[str, list[str]]:
    """Quita Markdown y separa la línea «Opciones: A | B» (botones del globo), filtrando metacomentarios."""
    opciones: list[str] = []
    lineas = []
    detalles: list[str] = []      # «A. Buscar archivos» bajo una línea «Opciones: A | B | C»
    tras_opciones = False
    for linea in str(texto or "").splitlines():
        m = re.match(r"^[\s>#*_-]*opciones\**\s*:\s*\**\s*(.*)$", linea, re.IGNORECASE)
        if m:
            opciones = [o.strip(" *`")[:60] for o in m.group(1).split("|") if o.strip(" *`")][:4]
            detalles, tras_opciones = [], True
            continue
        if tras_opciones and linea.strip():
            d = re.match(r"^\s*(?:[-*•]\s*)?\**\(?(?:[A-Da-d]|[1-4])[.):\-]\**\s+(.+)$", linea)
            solo_letras = not opciones or all(
                re.fullmatch(r"\(?(?:opci[oó]n\s+)?(?:[A-Da-d]|[1-4])\)?\.?", o, re.IGNORECASE) for o in opciones)
            if d and solo_letras:
                detalles.append(d.group(1).strip(" *`")[:60])
                continue
            tras_opciones = False
        lineas.append(linea)
    if len(detalles) >= 2:
        opciones = detalles[:4]
    elif opciones and all(re.fullmatch(r"\(?(?:opci[oó]n\s+)?(?:[A-Da-d]|[1-4])\)?\.?", o, re.IGNORECASE) for o in opciones):
        opciones = []             # solo letras sin su explicación: no sirven como botones
    opciones = [o for o in opciones if not _ES_META_OPCION_MASCOTA.match(o.strip())]
    t = "\n".join(lineas)
    t = re.sub(r"```[\s\S]*?```", " ", t)
    t = re.sub(r"(?m)^\s*[-=_*~+#/:|.─━═┄┅┈┉·•\s]{3,}\s*$", " ", t)
    t = re.sub(r"[─━│┃┌┐└┘├┤┬┴┼═║╔╗╚╝╠╣╦╩╬▀▄█▌▐░▒▓]+", " ", t)
    t = re.sub(r"([=_~*+|/\\^<>#@\-])\1+", " ", t)
    t = re.sub(r"(\*\*|__|`|~~)", "", t)
    t = re.sub(r"(?m)^\s{0,3}(#{1,6}\s+|>\s?|[-*+]\s+|\d+[.)]\s+)", "", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
    return re.sub(r"\s+", " ", t).strip(), opciones


def mascota_decir(guardar: Callable[[dict], dict], texto: str, hablar: bool = True,
                  opciones: list[str] | None = None) -> dict[str, Any]:
    """Mini Clare muestra el texto en su globo del escritorio y, si hablar, lo dice en voz alta.
    guardar = función que escribe mini-clare-escritorio.json (la ventana de Matick la vigila)."""
    limpio, de_texto = texto_para_mascota(texto)
    if not limpio:
        raise ValueError("Escribe qué debe decir Mini Clare.")
    fuente = opciones if opciones is not None else de_texto
    opciones = [
        o.strip()[:60] for o in fuente
        if isinstance(o, str) and o.strip() and not _ES_META_OPCION_MASCOTA.match(o.strip())
    ][:4]
    resumen = ""
    for f in re.findall(r"[^.!?]+[.!?]+|[^.!?]+$", limpio):
        f = f.strip()
        if len(resumen) + len(f) + 1 > 236:
            break
        resumen = (resumen + " " + f).strip()
    resumen = resumen or (limpio[:235] + "…" if len(limpio) > 236 else limpio)
    guardado = guardar({"summary": resumen, "options": opciones})
    if hablar:
        envivo.registrar("voz", limpio[:500], {"mascota": True})
    return {"ok": True, "globo": guardado.get("summary", resumen), "opciones": opciones,
            "hablando": bool(hablar), "visible": guardado.get("visible", False)}


# ------------------------------------------------------------------ formato OpenAI
def mensajes_openai(data: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    """Convierte messages de OpenAI al formato de Matick: system → indicaciones; solo user/assistant; límites de Matick."""
    crudos = data.get("messages")
    if not isinstance(crudos, list) or not crudos:
        raise ValueError("messages debe ser una lista con al menos un mensaje")
    sistema: list[str] = []
    salida: list[dict[str, Any]] = []
    for m in crudos:
        if not isinstance(m, dict):
            raise ValueError("Cada mensaje debe ser un objeto")
        rol, contenido = m.get("role"), m.get("content")
        if isinstance(contenido, list):
            partes = []
            for p in contenido:
                if isinstance(p, dict) and p.get("type") == "text" and isinstance(p.get("text"), str) and p["text"].strip():
                    partes.append({"type": "text", "text": p["text"][:520000]})
                elif isinstance(p, dict) and p.get("type") == "image_url" and isinstance(p.get("image_url"), dict):
                    partes.append({"type": "image_url", "image_url": {"url": str(p["image_url"].get("url", ""))}})
            contenido = partes if any(x["type"] == "image_url" for x in partes) else " ".join(x["text"] for x in partes if x["type"] == "text")
        if rol in ("system", "developer"):
            if isinstance(contenido, str) and contenido.strip():
                sistema.append(contenido.strip())
            continue
        if rol not in ("user", "assistant"):
            continue  # tool/function: Matick usa sus propias herramientas
        if isinstance(contenido, str):
            contenido = contenido.strip()[:520000]
            if not contenido:
                continue
        if rol == "assistant" and not isinstance(contenido, str):
            continue
        if salida and salida[-1]["role"] == rol and isinstance(contenido, str) and isinstance(salida[-1]["content"], str):
            salida[-1]["content"] = (salida[-1]["content"] + "\n\n" + contenido)[:520000]
            continue
        salida.append({"role": rol, "content": contenido})
    while salida and salida[0]["role"] != "user":
        salida.pop(0)
    salida = salida[-12:]
    while len(salida) > 1 and sum(len(m["content"]) if isinstance(m["content"], str) else 0 for m in salida) > 600000:
        salida = salida[2:] if len(salida) > 2 else salida[1:]
    if not salida or salida[-1]["role"] != "user":
        raise ValueError("El último mensaje debe ser del usuario")
    return salida, "\n\n".join(sistema)[:4000]


def respuesta_openai(resultado: dict[str, Any], modelo: str) -> dict[str, Any]:
    stats = resultado.get("stats") or {}
    entrada = int(stats.get("input_tokens") or 0)
    salida = int(stats.get("total_output_tokens") or 0)
    return {"id": "chatcmpl-matick-%d" % int(time.time() * 1000), "object": "chat.completion",
            "created": int(time.time()), "model": modelo or "matick-local",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": str(resultado.get("content", ""))}}],
            "usage": {"prompt_tokens": entrada, "completion_tokens": salida, "total_tokens": entrada + salida},
            "matick": {
                k: resultado.get(k)
                for k in (
                    "stats", "rag_sources", "permiso", "completado_en",
                    "pdf", "blender", "blender_artifact", "freecad", "office", "excel",
                    "archivos_movil", "herramientas_usadas",
                )
                if resultado.get(k) is not None
            }}


# ------------------------------------------------------------------ SSE
class EmisorSSE:
    """Escribe Server-Sent Events en la conexión. formato = 'matick' (eventos con nombre) u 'openai' (chunks)."""

    def __init__(self, wfile, formato: str, modelo: str = "") -> None:
        self.wfile = wfile
        self.formato = formato
        self.modelo = modelo or "matick-local"
        self.ident = "chatcmpl-matick-%d" % int(time.time() * 1000)
        self.lock = threading.Lock()
        self.vivo = True
        self.respuesta: list[str] = []
        self.tokens = 0
        self.t0 = time.perf_counter()

    def _escribir(self, texto: str) -> None:
        if not self.vivo:
            return
        with self.lock:
            try:
                self.wfile.write(texto.encode("utf-8"))
                self.wfile.flush()
            except OSError:
                self.vivo = False

    def evento(self, nombre: str, datos: Any) -> None:
        self._escribir("event: %s\ndata: %s\n\n" % (nombre, json.dumps(datos, ensure_ascii=False)))

    def _chunk(self, delta: dict[str, Any], fin: str | None = None, extra: dict | None = None) -> None:
        obj = {"id": self.ident, "object": "chat.completion.chunk", "created": int(time.time()), "model": self.modelo,
               "choices": [{"index": 0, "delta": delta, "finish_reason": fin}]}
        if extra:
            obj.update(extra)
        self._escribir("data: %s\n\n" % json.dumps(obj, ensure_ascii=False))

    def inicio(self) -> None:
        if self.formato == "openai":
            self._chunk({"role": "assistant", "content": ""})
        else:
            self.evento("inicio", {"ok": True, "t": time.time()})

    def oyente(self, clase: str, datos: dict[str, Any]) -> None:
        if clase == "delta":
            texto = str(datos.get("texto", ""))
            if not texto:
                return
            if datos.get("canal") == "respuesta":
                self.respuesta.append(texto)
                self.tokens += 1
            if self.formato == "openai":
                self._chunk({"content": texto} if datos.get("canal") == "respuesta" else {"reasoning_content": texto})
            else:
                seg = max(time.perf_counter() - self.t0, 1e-6)
                self.evento("token", {"canal": datos.get("canal"), "texto": texto, "tokens": self.tokens,
                                      "tok_s": round(self.tokens / seg, 1)})
        elif self.formato == "matick":
            self.evento("progreso" if clase == "progreso" else "actividad", datos)

    def latido(self) -> None:
        self._escribir(": vivo\n\n")

    def fin(self, status: int, datos: dict[str, Any]) -> None:
        if status >= 400:
            if self.formato == "openai":
                self._escribir("data: %s\n\n" % json.dumps({"error": {"message": datos.get("error", "Error"), "code": status}},
                                                            ensure_ascii=False))
                self._escribir("data: [DONE]\n\n")
            else:
                self.evento("error", {"status": status, **datos})
            return
        final = str(datos.get("content", ""))
        if self.formato == "openai":
            enviado = "".join(self.respuesta)
            if final.strip() != enviado.strip():  # la respuesta final cambió (herramientas, avisos): se completa
                resto = final[len(enviado):] if final.startswith(enviado) else ("\n\n" + final if enviado else final)
                if resto:
                    self._chunk({"content": resto})
            r = respuesta_openai(datos, self.modelo)
            self._chunk({}, "stop", {"usage": r["usage"]})
            self._escribir("data: [DONE]\n\n")
        else:
            self.evento("fin", datos)
