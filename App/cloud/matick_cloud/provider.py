"""Proveedor mínimo de chat compatible con OpenAI.

No incluye pesos, CUDA, drivers ni dependencias externas. Se conecta por HTTP
a un servidor de inferencia administrado por el usuario.
"""
from __future__ import annotations

import json
import os
import re
import time
from collections import deque
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import codex, envivo
from .models import PARAMS, valid_params
from .rag import DEFAULT_SYSTEM_PROMPT


class ProviderUnavailable(Exception):
    """Proveedor no configurado o temporalmente inaccesible."""


class ProviderResponseError(Exception):
    """El proveedor devolvió un resultado inválido."""


class NoRedirect(HTTPRedirectHandler):
    """Never forward a chat request or API key to a redirect destination."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # urllib normally follows POST -> GET on 301/302/303, forwarding Authorization.
        # Returning None makes the opener raise HTTPError instead.
        return None


_NOTA_IDIOMA = ""  # probado: el modelo sigue pensando en inglés y la nota se filtraba a la respuesta


def _con_contexto_del_turno(messages, contexto: str):
    """Antepone el contexto recuperado al último mensaje de la persona (solo en la petición; no se guarda)."""
    bloque = ("[CONTEXTO DE MATICK PARA ESTE TURNO: recuerdos, documentos e indicaciones del sistema. "
              "Úsalo para responder; no lo cites ni lo repitas tal cual.]\n" + contexto.strip() +
              "\n[FIN DEL CONTEXTO]\n\nMensaje de la persona:\n")
    copia = list(messages)
    for i in range(len(copia) - 1, -1, -1):
        m = copia[i]
        if m.get("role") != "user":
            continue
        c = m.get("content")
        if isinstance(c, str):
            copia[i] = {**m, "content": bloque + c}
        elif isinstance(c, list):
            copia[i] = {**m, "content": [{"type": "text", "text": bloque}, *c]}
        break
    return copia


def _con_nota_de_idioma(messages, activo: bool):
    """Pide que el razonamiento salga en español con una nota al último mensaje de la persona (solo en la petición)."""
    if not activo:
        return messages
    copia = list(messages)
    for i in range(len(copia) - 1, -1, -1):
        m = copia[i]
        if m.get("role") != "user":
            continue
        c = m.get("content")
        if isinstance(c, str):
            copia[i] = {**m, "content": c + _NOTA_IDIOMA}
        elif isinstance(c, list):
            partes = list(c)
            for j in range(len(partes) - 1, -1, -1):
                if isinstance(partes[j], dict) and partes[j].get("type") == "text":
                    partes[j] = {**partes[j], "text": str(partes[j].get("text", "")) + _NOTA_IDIOMA}
                    break
            copia[i] = {**m, "content": partes}
        break
    return copia


_MARCA_FILTRADA_RX = re.compile(r"(?:<\|?tool_call\|?>|<\|channel>|<\|\")[\s\S]*$")
_COLA_ARG_FILTRADA_RX = re.compile(
    r'\}?(?:\\n|\s)*,\s*(?:lenguaje|accion|archivo|carpeta|comando|objetivo|direccion|cantidad|nombre)\s*:.*$',
    re.S,
)


def _limpiar_arg_herramienta(valor: Any) -> Any:
    if isinstance(valor, str):
        limpio = _MARCA_FILTRADA_RX.sub("", valor)
        if limpio != valor:
            limpio = limpio.rstrip().rstrip("}")
        limpio = _COLA_ARG_FILTRADA_RX.sub("", limpio)
        return limpio.strip() if limpio != valor else valor
    if isinstance(valor, dict):
        return {k: _limpiar_arg_herramienta(v) for k, v in valor.items()}
    return valor


def _parsear_args_herramienta(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return _limpiar_arg_herramienta(raw)
    if not isinstance(raw, str):
        raise ValueError("estructura inválida")
    candidato = raw.strip() or "{}"
    try:
        parsed = json.loads(candidato)
    except json.JSONDecodeError:
        cortado = _MARCA_FILTRADA_RX.sub("", candidato).strip()
        if cortado and not cortado.endswith("}"):
            cortado += "}"
        parsed = json.loads(cortado)
    if not isinstance(parsed, dict):
        raise ValueError("estructura inválida")
    return _limpiar_arg_herramienta(parsed)


class OpenAICompatibleProvider:
    def __init__(self, base_url: str = "", model: str = "", api_key: str = "") -> None:
        self.model = model.strip()
        self.api_key = api_key
        self.opener = build_opener(NoRedirect())
        self.base_url = base_url.strip().rstrip("/")
        if self.base_url:
            url = urlsplit(self.base_url)
            if (
                url.scheme not in ("http", "https")
                or not url.hostname or url.username or url.password
                or url.query or url.fragment
                or url.path not in ("", "/v1")
            ):
                raise ValueError("MATICK_MODEL_BASE_URL debe terminar opcionalmente en /v1 y no tener credenciales")
            # urlsplit() does not validate the port until .port is accessed.
            # Reject malformed/out-of-range ports at configuration time, not
            # during a chat request where they could become an HTTP 500.
            try:
                _ = url.port
            except ValueError as exc:
                raise ValueError("MATICK_MODEL_BASE_URL contiene un puerto inválido") from exc
            if (url.port == 1234 or "lmstudio" in url.hostname.casefold()
                    or "unsloth" in url.hostname.casefold()):
                raise ValueError("Matick no se conecta a LM Studio ni Unsloth")
            if url.scheme == "http" and url.hostname.lower() not in ("localhost", "127.0.0.1", "::1"):
                raise ValueError("El proveedor remoto requiere HTTPS")
            if url.scheme == "https" and not self.api_key:
                raise ValueError("Proveedor HTTPS requiere MATICK_MODEL_API_KEY")
        if self.model and not self.base_url:
            raise ValueError("MATICK_MODEL_ID requiere MATICK_MODEL_BASE_URL")

    @classmethod
    def from_env(cls) -> "OpenAICompatibleProvider":
        try:
            return cls(
                os.environ.get("MATICK_MODEL_BASE_URL", ""),
                os.environ.get("MATICK_MODEL_ID", ""),
                os.environ.get("MATICK_MODEL_API_KEY", ""),
            )
        except ValueError:
            # Una variable heredada inválida no debe tumbar el backend local.
            return cls()

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.model)

    @staticmethod
    def _detectar_bucle(texto: str) -> bool:
        """Detecta si el modelo entró en bucle repetitivo (ej. Qwen3.5-4B repitiendo frases en <think>)."""
        if len(texto) < 320:
            return False
        cola = texto[-1200:]
        for largo in (96, 64, 44):
            if len(cola) >= largo * 4:
                patron = cola[-largo:]
                if patron.strip() and cola.count(patron) >= 4:
                    return True
        return False

    def _leer_stream(self, response, inicio_pedido: float | None = None,
                     razonar_es: bool = False, max_thinking_tokens: int = 0) -> tuple[dict, dict, float]:
        """Lee la respuesta en streaming de llama.cpp y muestra el razonamiento y los tok/s EN VIVO.

        razonar_es: oculta texto en inglés durante el streaming para nunca mostrar otro idioma antes de traducirlo.
        """
        ev = envivo.abrir("razonamiento", "Pensando…", {"tps": 0.0, "tokens": 0, "fin": False})
        t0 = inicio_pedido if inicio_pedido is not None else time.perf_counter()
        primero = None
        n = 0
        n_razon = 0
        pensamiento_truncado = False
        bucle_detectado = False
        ventana: deque = deque()
        razon: list[str] = []
        cont: list[str] = []
        llamadas: dict = {}
        usage = timings = None
        pensando = False
        ultimo_pintado = 0.0
        tps = 0.0
        # La respuesta también se escribe EN VIVO (token por token) en «En vivo», no solo el razonamiento.
        ev_resp: int | None = None
        n_resp = 0
        _en_re = re.compile(r"\b(thinking\s+process|thought\s+process|analyze|let's|first|need|should|check|this|that|with|for|we|the|user|project|files?)\b", re.I)
        _es_re = re.compile(r"\b(el|la|los|las|de|del|que|en|para|con|por|como|vamos|primero|debo|revisar|archivo|paso)\b", re.I)

        def pintar(fin: bool = False, prom: float | None = None, tokens: int | None = None) -> None:
            nonlocal ev_resp
            texto = "".join(razon).strip()
            muestra_r = texto[:1200]
            en_hits = len(_en_re.findall(muestra_r))
            es_hits = len(_es_re.findall(muestra_r))
            if not texto:
                texto = "(respuesta directa sin pasos intermedios)" if fin else "Pensando…"
            elif razonar_es and (en_hits >= 2 and en_hits >= es_hits or "thinking process" in muestra_r.lower()):
                texto = codex.traducir_razonamiento_rapido_es(muestra_r) or "Pensando en español de México…"
            meta = {"tps": round(tps, 1), "tokens": tokens if tokens is not None else n, "fin": fin}
            if fin:
                meta["prom"] = round(prom or 0.0, 1)
                meta["seg"] = round(time.perf_counter() - (primero or t0), 1)
            envivo.actualizar(ev, texto, meta)
            visible = "".join(cont).strip()
            if visible and ev_resp is None:
                ev_resp = envivo.abrir("respuesta", visible, {"tps": 0.0, "tokens": 0, "fin": False, "vivo": True})
                envivo.marcar_respuesta_en_vivo(ev_resp)
            if ev_resp is not None:
                envivo.actualizar(ev_resp, visible, dict(meta, tokens=n_resp if not fin else meta["tokens"], vivo=True))
            envivo.emitir("progreso", dict(meta, respuesta_tokens=n_resp))

        try:
            for linea in response:
                linea = linea.decode("utf-8", "replace").strip()
                if not linea.startswith("data:"):
                    continue
                dato = linea[5:].strip()
                if dato == "[DONE]":
                    break
                try:
                    obj = json.loads(dato)
                except ValueError:
                    continue
                if isinstance(obj.get("usage"), dict):
                    usage = obj["usage"]
                if isinstance(obj.get("timings"), dict):
                    timings = obj["timings"]
                opciones = obj.get("choices") or []
                delta = (opciones[0].get("delta") if opciones else None) or {}
                r = delta.get("reasoning_content")
                c = delta.get("content")
                hubo = False
                if isinstance(r, str) and r:
                    razon.append(r)
                    n_razon += 1
                    if not razonar_es:
                        envivo.emitir("delta", {"canal": "razonamiento", "texto": r})
                    hubo = True
                if isinstance(c, str) and c:
                    # Modelos que escriben el razonamiento entre <think> y </think> dentro del contenido.
                    while c:
                        if pensando:
                            fin_i = c.find("</think>")
                            if fin_i < 0:
                                razon.append(c)
                                n_razon += 1
                                if not razonar_es:
                                    envivo.emitir("delta", {"canal": "razonamiento", "texto": c})
                                c = ""
                            else:
                                razon.append(c[:fin_i])
                                n_razon += 1
                                if not razonar_es:
                                    envivo.emitir("delta", {"canal": "razonamiento", "texto": c[:fin_i]})
                                c = c[fin_i + 8:]
                                pensando = False
                        else:
                            ini = c.find("<think>")
                            pedazo = c if ini < 0 else c[:ini]
                            if pedazo:
                                cont.append(pedazo)
                                n_resp += 1
                                envivo.emitir("delta", {"canal": "respuesta", "texto": pedazo})
                            if ini < 0:
                                c = ""
                            else:
                                c = c[ini + 7:]
                                pensando = True
                    hubo = True
                for tc in delta.get("tool_calls") or []:
                    slot = llamadas.setdefault(tc.get("index", 0), {"id": "", "name": "", "args": ""})
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["name"] += fn["name"]
                    if isinstance(fn.get("arguments"), str):
                        slot["args"] += fn["arguments"]
                    hubo = True
                if hubo:
                    ahora = time.perf_counter()
                    if primero is None:
                        primero = ahora
                    n += 1
                    ventana.append(ahora)
                    while ventana and ahora - ventana[0] > 1.5:
                        ventana.popleft()
                    if len(ventana) > 1 and ahora > ventana[0]:
                        tps = (len(ventana) - 1) / (ahora - ventana[0])
                    if ahora - ultimo_pintado > 0.2:
                        ultimo_pintado = ahora
                        pintar()
                    # Freno anti-bucle y presupuesto de pensamiento para modelos compactos (evita 15k+ tokens colgados)
                    if max_thinking_tokens > 0 and n_razon >= max_thinking_tokens and not cont and not llamadas:
                        pensamiento_truncado = True
                        envivo.registrar("aviso", "El pensamiento alcanzó el límite compacto (%d tokens); cierro pensamiento para responder directo." % max_thinking_tokens)
                        break
                    if n >= 160 and (n % 64) == 0:
                        if self._detectar_bucle("".join(razon[-180:])) or self._detectar_bucle("".join(cont[-180:])):
                            bucle_detectado = True
                            envivo.registrar("aviso", "Se detectó bucle repetitivo en la generación; corto el ciclo para responder limpio.")
                            break
        except (HTTPError, URLError, TimeoutError, OSError):
            envivo.actualizar(ev, "".join(razon).strip() or "Pensando…", {"tps": 0.0, "tokens": n, "fin": True, "prom": 0.0, "seg": 0.0})
            raise
        fin = time.perf_counter()
        total = n
        if isinstance(usage, dict) and isinstance(usage.get("completion_tokens"), int):
            total = usage["completion_tokens"]
        prom = 0.0
        if isinstance(timings, dict) and isinstance(timings.get("predicted_per_second"), (int, float)):
            prom = float(timings["predicted_per_second"])
        elif primero is not None and fin > primero:
            prom = total / (fin - primero)
        tps = 0.0
        pintar(True, prom, total)
        mensaje = {"content": "".join(cont),
                   "tool_calls": [{"id": v["id"] or ("call_%d" % k), "type": "function",
                                   "function": {"name": v["name"], "arguments": v["args"] or "{}"}}
                                  for k, v in sorted(llamadas.items())]}
        resultado = {"usage": usage if isinstance(usage, dict) else {}, "tok_s_promedio": round(prom, 1),
                     "primer_delta_ms": round((primero - t0) * 1000, 1) if primero is not None else None,
                     "pensamiento_truncado": pensamiento_truncado,
                     "bucle_detectado": bucle_detectado}
        if razonar_es:
            resultado["razonamiento"] = "".join(razon)
            resultado["razonamiento_evento"] = ev
        return mensaje, resultado, fin - t0

    def respond(self, messages: list[dict[str, object]], params: dict | None = None,
                *, timeout: int = 25, llama_cpp: bool = False,
                colibri_backend: bool = False,
                system_prompt: str | None = None,
                system_context: str | None = None,
                turn_context: str | None = None,
                tools: list[dict[str, object]] | None = None,
                tool_choice: str | None = None, razonar_es: bool = False) -> dict[str, object]:
        if not self.configured:
            raise ProviderUnavailable("No hay un modelo configurado en Matick Studio LM")
        # OpenAI-compatible no garantiza top_k, min_p, repeat_penalty ni reasoning.
        # Solo reenviar opciones estándar; nunca fingir que se aplicaron las demás.
        options = valid_params(params if params is not None else {}, PARAMS)
        custom_system = options.pop("system_prompt", "")
        forwarded = {key: options[key] for key in ("temperature", "top_p") if key in options}
        if "max_output_tokens" in options:
            # -1 (o 0): sin tope propio; el modelo escribe hasta terminar o llenar el contexto cargado.
            if colibri_backend and int(options["max_output_tokens"]) <= 0:
                forwarded.pop("max_tokens", None)
            else:
                forwarded["max_tokens"] = -1 if int(options["max_output_tokens"]) <= 0 else options["max_output_tokens"]
        if llama_cpp and not colibri_backend:
            # llama.cpp acepta estos parámetros. Nunca enviarlos a proveedores
            # externos OpenAI-compatible que podrían ignorarlos.
            for key in ("top_k", "min_p", "repeat_penalty", "repeat_last_n",
                        "presence_penalty", "frequency_penalty", "typical_p",
                        "mirostat", "mirostat_eta", "mirostat_tau", "seed",
                        "dynatemp_range", "dry_multiplier", "dry_base", "dry_allowed_length",
                        "dry_penalty_last_n", "xtc_probability", "xtc_threshold", "top_n_sigma"):
                if key in options:
                    forwarded[key] = options[key]
            reasoning_format = options.get("reasoning_format", "auto")
            if reasoning_format != "auto":
                forwarded["reasoning_format"] = reasoning_format
            output_format = options.get("structured_format", "off")
            if output_format == "json_schema":
                try:
                    schema = json.loads(options.get("json_schema", ""))
                except (ValueError, TypeError) as exc:
                    raise ValueError("Esquema JSON inválido") from exc
                if not isinstance(schema, dict):
                    raise ValueError("El esquema JSON debe ser un objeto")
                forwarded["response_format"] = {"type": "json_schema", "schema": schema}
            elif output_format == "grammar":
                grammar = options.get("grammar", "").strip()
                if not grammar:
                    raise ValueError("Escribe la gramática GBNF antes de usarla")
                forwarded["grammar"] = grammar
        if llama_cpp:
            reasoning = options.get("reasoning", "auto")
            if reasoning != "auto":
                forwarded["reasoning_effort"] = {
                    "off": "none", "on": "medium", "minimal": "minimal", "low": "low",
                    "medium": "medium", "high": "high", "xhigh": "xhigh", "max": "max",
                }[reasoning]
            kwargs = options.get("chat_template_kwargs", "").strip()
            if kwargs:
                try:
                    parsed_kwargs = json.loads(kwargs)
                except ValueError as exc:
                    raise ValueError("Opciones de plantilla JSON inválidas") from exc
                if not isinstance(parsed_kwargs, dict):
                    raise ValueError("Las opciones de plantilla deben ser un objeto JSON")
                forwarded["chat_template_kwargs"] = parsed_kwargs
            stop_sequences = options.get("stop_sequences", "")
            if stop_sequences.strip():
                stops = [line[:256] for line in stop_sequences.splitlines() if line][:8]
                forwarded["stop"] = stops
        system_prompt = (system_prompt or DEFAULT_SYSTEM_PROMPT)[:14000]  # el mensaje de sistema completo (antes se cortaba a 8000)
        if custom_system:
            system_prompt += "\n\nIndicaciones adicionales para este modelo:\n" + custom_system[:4000]
        if system_context:
            system_prompt += "\n\n" + system_context[:18000]
        if turn_context and turn_context.strip():
            if llama_cpp:
                # Lo que cambia en cada turno (recuerdos, RAG, bitácora) viaja junto al último mensaje de la persona y
                # no en el sistema: el inicio del prompt queda idéntico entre turnos y llama.cpp reutiliza su caché.
                messages = _con_contexto_del_turno(messages, turn_context[:14000])
            else:
                system_prompt += "\n\n" + turn_context[:14000]
        if llama_cpp:
            system_prompt += (
                "\n\nIDIOMA, TRATO Y VELOCIDAD OBLIGATORIA: dirígete siempre a Morlet como «Mi Lord» y piensa y responde "
                "SIEMPRE 100% en español mexicano natural. Si usas bloque de pensamiento, sé ultra conciso (1 a 2 frases "
                "directas en español al grano, sin listas en inglés ni borradores repetidos) y responde de inmediato."
            )
        transmitted =set(forwarded) | ({"max_output_tokens"} if "max_tokens" in forwarded else set())
        transmitted.discard("max_tokens")
        if llama_cpp and not colibri_backend:
            transmitted.update(("reasoning", "reasoning_format", "structured_format", "json_schema",
                                "grammar", "chat_template_kwargs", "stop_sequences"))
        elif llama_cpp and colibri_backend:
            transmitted.update(("reasoning", "chat_template_kwargs", "stop_sequences"))
        if custom_system:
            transmitted.add("system_prompt")
        not_forwarded = sorted(set(options) - transmitted)
        url = self.base_url + ("" if self.base_url.endswith("/v1") else "/v1") + "/chat/completions"
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system_prompt}, *_con_nota_de_idioma(messages, llama_cpp)],
            **({"max_tokens": 1024} if not colibri_backend else {}),
            **forwarded,
            "stream": False,
        }
        if llama_cpp:
            payload["stream"] = True
            if not colibri_backend:
                payload["stream_options"] = {"include_usage": True}
                if "presence_penalty" not in payload and "repeat_penalty" not in payload:
                    payload["presence_penalty"] = 0.6
            if forwarded.get("reasoning_effort") not in (None, "none"):
                # En esfuerzo bajo (low/minimal) bastan 1024 tokens; en medio/alto damos 3072.
                if int(forwarded.get("max_tokens", 0) or 0) != -1:
                    piso_tok = 1024 if forwarded.get("reasoning_effort") in ("low", "minimal") else 3072
                    payload["max_tokens"] = max(int(forwarded.get("max_tokens", 0) or 0), piso_tok)
                kw = dict(payload.get("chat_template_kwargs") or {})
                kw.setdefault("enable_thinking", True)
                payload["chat_template_kwargs"] = kw
            elif forwarded.get("reasoning_effort") == "none":
                kw = dict(payload.get("chat_template_kwargs") or {})
                kw.setdefault("enable_thinking", False)
                payload["chat_template_kwargs"] = kw
        if tools:
            if not llama_cpp:
                raise ValueError("Las herramientas Work solo se permiten con el motor local de Matick.")
            if len(tools) > 64:
                raise ValueError("El catálogo de herramientas excede el límite de Matick.")
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice if tool_choice in ("auto", "required") else "auto"
        max_think_tok = 0
        if llama_cpp:
            eff = forwarded.get("reasoning_effort")
            if eff in ("low", "minimal"):
                max_think_tok = 800
            elif eff == "medium":
                max_think_tok = 2400
        for attempt in (0, 1):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers = {"Content-Type": "application/json"}
            if self.api_key:
                headers["Authorization"] = "Bearer " + self.api_key
            req = Request(url, data=body, headers=headers, method="POST")
            started = time.perf_counter()
            try:
                with self.opener.open(req, timeout=timeout) as response:
                    if payload.get("stream"):
                        message, result, _seg = self._leer_stream(
                            response, started, razonar_es,
                            max_thinking_tokens=(0 if attempt else max_think_tok),
                        )
                        raw = b""
                    else:
                        raw = response.read(8 * 1024 * 1024 + 1)
                http_roundtrip_ms = round((time.perf_counter() - started) * 1000, 1)
            except (HTTPError, URLError, TimeoutError, OSError) as exc:
                # No divulgar URL, tokens ni cuerpo de error de proveedores externos.
                if llama_cpp and isinstance(exc, HTTPError):  # el motor local es nuestro: el detalle sí ayuda
                    try:
                        cuerpo = exc.read(600).decode("utf-8", "replace")
                    except Exception:  # noqa: BLE001
                        cuerpo = ""
                    envivo.registrar("error", "Matick.cpp (%s) rechazó la petición (HTTP %s): %s" % ("Colibrì" if colibri_backend else "CUDA/NVMe", exc.code, cuerpo))
                    m = re.search(r"request \((\d+) tokens\) exceeds the available context size \((\d+) tokens\)", cuerpo)
                    if m:   # explicación honesta en vez de «no respondió»
                        raise ProviderUnavailable(
                            "El mensaje no cabe en el contexto del modelo: necesita %s tokens y el modelo está cargado con %s. "
                            "El límite puede incluir instrucciones y herramientas, no solo el historial del chat; por eso /compact puede no reducirlo. "
                            "Matick reintenta con el paquete recortado en Trabajo. Si aún falla, reduce documentos/herramientas o aumenta el contexto "
                            "solo si el modelo y la memoria disponible lo permiten."
                            % ("{:,}".format(int(m.group(1))), "{:,}".format(int(m.group(2))))) from exc
                raise ProviderUnavailable("No fue posible consultar el proveedor de IA configurado") from exc
            if len(raw) > 8 * 1024 * 1024:
                raise ProviderResponseError("Respuesta del proveedor demasiado grande")
            try:
                if not payload.get("stream"):
                    result = json.loads(raw)
                    message = result["choices"][0]["message"]
                content = message.get("content") or ""
                tool_calls = message.get("tool_calls") or []
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                raise ProviderResponseError("Respuesta inválida del proveedor") from exc
            if attempt == 0 and llama_cpp and not content.strip() and not tool_calls and (
                result.get("pensamiento_truncado") or result.get("bucle_detectado")
            ):
                # Reintento inmediato sin pensamiento para entregar respuesta limpia en 1-2 s.
                payload["reasoning_effort"] = "none"
                kw_retry = dict(payload.get("chat_template_kwargs") or {})
                kw_retry["enable_thinking"] = False
                payload["chat_template_kwargs"] = kw_retry
                payload["presence_penalty"] = max(float(payload.get("presence_penalty") or 0.0), 0.8)
                continue
            if not isinstance(content, str) or (not content.strip() and not tool_calls):
                # HTTP 200 con contenido vacío no es una inferencia completada. Suele pasar cuando el modelo
                # gasta todos los tokens "pensando" (reasoning_content) y no llega a escribir la respuesta.
                # reintento-sin-razonamiento: una sola vez, sin razonamiento y con más margen de tokens.
                if attempt == 0 and isinstance(content, str):
                    payload = dict(payload)
                    if int(payload.get("max_tokens", 1024)) != -1:
                        payload["max_tokens"] = min(max(int(payload.get("max_tokens", 1024)) * 2, 2048), 4096)
                    if llama_cpp:
                        kwargs = dict(payload.get("chat_template_kwargs") or {})
                        kwargs["enable_thinking"] = False
                        payload["chat_template_kwargs"] = kwargs
                    continue
                raise ProviderResponseError(
                    "El modelo no escribió respuesta (se quedó sin tokens pensando) ni al reintentar sin razonamiento")

            break
        if not isinstance(tool_calls, list) or len(tool_calls) > 8:
            raise ProviderResponseError("El modelo devolvió una lista de llamadas a herramientas inválida")
        normalized_calls = []
        for call in tool_calls:
            try:
                function = call["function"]
                name = function["name"]
                raw_arguments = function.get("arguments", "{}")
                arguments = _parsear_args_herramienta(raw_arguments)
                if not isinstance(name, str) or not isinstance(arguments, dict):
                    raise ValueError("estructura inválida")
                call_id = call.get("id")
                if not isinstance(call_id, str) or not call_id:
                    raise ValueError("falta id")
                normalized_calls.append({"id": call_id[:128], "type": "function",
                                         "function": {"name": name[:128], "arguments": arguments}})
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                raise ProviderResponseError("El modelo devolvió argumentos de herramienta inválidos") from exc
        # El tiempo incluye transporte HTTP, no es velocidad de decodificación.
        stats = {"http_roundtrip_ms": http_roundtrip_ms}
        if isinstance(result, dict) and result.get("tok_s_promedio"):
            stats["tokens_per_second"] = result["tok_s_promedio"]
        if isinstance(result, dict) and isinstance(result.get("primer_delta_ms"), (int, float)):
            stats["primer_delta_ms"] = result["primer_delta_ms"]
        usage = result.get("usage") if isinstance(result, dict) else None
        if isinstance(usage, dict):
            for source, target in (("prompt_tokens", "input_tokens"),
                                   ("completion_tokens", "total_output_tokens")):
                count = usage.get(source)
                # JavaScript chat clients cannot represent larger integers exactly.
                if type(count) is int and 0 <= count <= (1 << 53) - 1:
                    stats[target] = count
        return {
            "model": self.model,
            "content": content[:2000000],
            "stats": stats,
            "parameters_forwarded": sorted(forwarded),
            "parameters_not_forwarded": not_forwarded,
            "tool_calls": normalized_calls,
            **({"razonamiento": result.get("razonamiento", ""),
                "razonamiento_evento": result.get("razonamiento_evento")} if razonar_es else {}),
        }
