"""Coordinación eficiente de contexto, herramientas y clientes OpenAI para Matick Studio LM."""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

from . import codex, rag

ACTIVAR_HERRAMIENTAS_NOMBRE = "activar_herramientas"
BUSCAR_HABILIDADES_NOMBRE = "buscar_habilidades"
CONSULTAR_CONOCIMIENTO_NOMBRE = "consultar_conocimiento"
GRUPOS_CATALOGO = (
    "archivos", "codigo", "web", "multimedia", "escritorio", "mcp", "telefono",
    "reversa", "ojo_de_dios", "documentos", "diseno3d", "juegos", "creador_juegos", "musica", "conectores",
    "calidad",
)

ACTIVAR_HERRAMIENTAS_TOOL = {"type": "function", "function": {
    "name": ACTIVAR_HERRAMIENTAS_NOMBRE,
    "description": (
        "Habilita bajo demanda bloques de herramientas no visibles todavía "
        "(escritorio, mcp, telefono, reversa, ojo_de_dios, diseno3d, documentos, juegos, creador_juegos, musica, conectores, multimedia, web, codigo, archivos y calidad)."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "grupos": {
                "type": "array",
                "items": {"type": "string", "enum": list(GRUPOS_CATALOGO)},
                "minItems": 1,
                "maxItems": 6,
                "description": "Grupos reales que necesitas activar para la siguiente ronda.",
            }
        },
        "required": ["grupos"],
    },
}}

BUSCAR_HABILIDADES_TOOL = {"type": "function", "function": {
    "name": BUSCAR_HABILIDADES_NOMBRE,
    "description": (
        "Busca bajo demanda entre todas las habilidades activas de Matick por tema o tarea y devuelve las mejores coincidencias para leer con leer_habilidad."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "consulta": {"type": "string", "description": "Tema o palabras clave (ej. blender, android, pdf, git, videojuegos, escritorio)."},
            "limite": {"type": "integer", "minimum": 1, "maximum": 12, "description": "Cantidad máxima de coincidencias (por defecto 6)."},
        },
        "required": ["consulta"],
    },
}}

CONSULTAR_CONOCIMIENTO_TOOL = {"type": "function", "function": {
    "name": CONSULTAR_CONOCIMIENTO_NOMBRE,
    "description": (
        "Consulta bajo demanda las colecciones RAG locales de Matick (matick, morlet_reloj, ingenieria_codigo, pc_dispositivos, web_conocimiento, claude, juegos, open_source, escrituras) cuando necesites documentación o contexto específico."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "consulta": {"type": "string", "description": "Pregunta o términos exactos a buscar en la base local."},
            "coleccion": {"type": "string", "description": "Opcional: id de colección específica (si se omite, elige automáticamente)."},
            "limite": {"type": "integer", "minimum": 1, "maximum": 8, "description": "Número de fragmentos a devolver (por defecto 4)."},
        },
        "required": ["consulta"],
    },
}}

_GRUPO_PATRONES: dict[str, re.Pattern[str]] = {
    "archivos": re.compile(r"^(buscar_archivos|listar_carpeta|tamano_carpeta|leer_archivo|buscar_en_archivos|ultimo_archivo|abrir_archivo|ver_imagen|archivo_.*)$"),
    "codigo": re.compile(r"^(matick_code|matick_code_agente|shell_ejecutar|revisar_codigo_en_equipo|codigo_.*|descompilar_app|reconstruir_app|reversa_estado)$"),
    "web": re.compile(r"^(web_buscar|web_leer|web_investigar|navegador)$"),
    "multimedia": re.compile(r"^(buscar_medios|archivos_parecidos|organizar_carpeta|duplicados_carpeta|clasificar_archivos|preguntar_a_carpeta|memoria|camara_accion|ver_imagen)$"),
    "escritorio": re.compile(r"^(pantalla_.*|raton_.*|teclado_.*|ventana_.*|fondo_.*|portapapeles_.*|accion_y_ver|mini_lote|app_abrir|proceso_cerrar|escritorio_.*|showui_.*|clic_elemento|cursor_.*)$"),
    "mcp": re.compile(r"^(cursor_.*|mcp_.*|pantalla_.*|raton_.*|teclado_.*|ventana_.*|fondo_.*|portapapeles_.*|accion_y_ver|mini_lote|app_abrir|proceso_cerrar|escritorio_.*|showui_.*|clic_elemento|remoto_.*)$"),
    "telefono": re.compile(r"^telefono_"),
    "reversa": re.compile(r"^(reversa_|descompilar_app$|reconstruir_app$)"),
    "ojo_de_dios": re.compile(r"^(find_aircraft|aircraft_in_area|get_aircraft_info|find_cctv_cameras|show_in_gods_eye_view|ojo_).*"),
    "documentos": re.compile(r"^(pdf_.*|fusionar_pdfs|hoja_de_calculo|office_cli|inventario_salvaje)$"),
    "diseno3d": re.compile(r"^(blender_modelar|freecad_modelar)$"),
    "juegos": re.compile(r"^(juego_(?!crear_videojuego|studio_).*|nsl_.*)$"),
    "creador_juegos": re.compile(r"^(juego_crear_videojuego|juego_studio_.*)$"),
    "musica": re.compile(r"^(reproducir_spotify|reproducir_youtube|control_multimedia|spotify_.*|musica_.*)$"),
    "conectores": re.compile(r"^(github_|drive_|spotify_cuenta|youtube_).*"),
    "calidad": re.compile(r"^calidad_"),
}

_ESENCIALES_COMPACTO = frozenset({
    "plan_tareas", BUSCAR_HABILIDADES_NOMBRE, "leer_habilidad", CONSULTAR_CONOCIMIENTO_NOMBRE,
    ACTIVAR_HERRAMIENTAS_NOMBRE, "buscar_archivos", "listar_carpeta", "leer_archivo",
    "matick_code", "web_buscar",
})

_ESENCIALES_ESCRITORIO = (
    "pantalla_ver", "accion_y_ver", "ventana_listar", "ventana_activar",
    "ventana_controles", "app_abrir", "raton_clic", "teclado_escribir", "teclado_tecla",
)

_ESENCIALES_8K = frozenset({
    "plan_tareas", BUSCAR_HABILIDADES_NOMBRE, "leer_habilidad", "aprender_habilidad",
    CONSULTAR_CONOCIMIENTO_NOMBRE, "decidir_opciones", "memoria",
    "buscar_archivos", "listar_carpeta", "leer_archivo", "buscar_en_archivos",
    "matick_code", "matick_code_agente", "web_buscar", "web_leer", "web_investigar",
    "delegar_subagente", "crear_subagente", ACTIVAR_HERRAMIENTAS_NOMBRE,
})

_ESENCIALES_BASE = _ESENCIALES_8K | frozenset({
    "navegador", "cursor_estado", "cursor_herramientas", "cursor_llamar",
    "escritorio_uitars", "showui_ubicar", "escritorio_showui", "pantalla_elementos", "clic_elemento",
})

_RX_COMPACTO_NOMBRE = re.compile(r"(?:^|[^0-9])(0\.?6b|0\.?8b|1\.?5b|1\.?7b|2b|3b|4b|e2b|e4b|7b|8b|9b)(?:[^0-9a-z]|$)", re.I)
_RX_GRANDE_NOMBRE = re.compile(r"(?:^|[^0-9])(14b|20b|24b|27b|30b|32b|35b|70b|72b|120b)(?:[^0-9a-z]|$)", re.I)
_RX_GEMMA_E2B = re.compile(r"gemma[-_. ]?4[-_. ]?e2b|e2b[-_. ]?mexicano", re.I)


def es_modelo_compacto(model_id: str = "", info: dict[str, Any] | None = None) -> bool:
    """Detecta modelos pequeños/compactos (<= 6.8 GB o 0.6B–9B, ej. Qwen3.5-4B-Q4_K_M) que rinden mucho mejor
    con prompt lean, divulgación progresiva bajo demanda y catálogo enfocado de herramientas."""
    etiqueta = " ".join(
        str(x or "")
        for x in (
            model_id,
            (info or {}).get("name"),
            (info or {}).get("relative_path"),
        )
    )
    if _RX_GRANDE_NOMBRE.search(etiqueta):
        return False
    size_b = int((info or {}).get("size_bytes") or 0)
    if size_b > 0:
        if size_b <= int(6.8 * (1024 ** 3)):
            return True
        if size_b >= int(8.5 * (1024 ** 3)):
            return False
    return bool(_RX_COMPACTO_NOMBRE.search(etiqueta))


def es_gemma_e2b(model_id: str = "", info: dict[str, Any] | None = None) -> bool:
    """Identifica Gemma 4 E2B (único modelo que usó los alias legacy Buscar/Editar/Crear/Ejecutar)."""
    etiqueta = " ".join(
        str(x or "")
        for x in (
            model_id,
            (info or {}).get("name"),
            (info or {}).get("relative_path"),
        )
    )
    return bool(_RX_GEMMA_E2B.search(etiqueta))


def _compactar_schema_tool(tool: dict[str, Any], desc_limit: int) -> dict[str, Any]:
    """Recorta descripciones largas de herramientas y propiedades manteniendo parámetros exactos."""
    t_c = dict(tool)
    fn = dict(tool.get("function") or {})
    if isinstance(fn.get("description"), str) and len(fn["description"]) > desc_limit:
        fn["description"] = fn["description"][:max(20, desc_limit - 1)] + "…"
    params = fn.get("parameters")
    if isinstance(params, dict) and isinstance(params.get("properties"), dict):
        props = {}
        for pk, pv in params["properties"].items():
            if isinstance(pv, dict):
                nv = {k: v for k, v in pv.items() if k != "description"}
                if isinstance(pv.get("description"), str) and len(pv["description"]) <= 90:
                    nv["description"] = pv["description"]
                props[pk] = nv
            else:
                props[pk] = pv
        fn["parameters"] = {**params, "properties": props}
    t_c["function"] = fn
    return t_c


def _norm(texto: str) -> str:
    n = unicodedata.normalize("NFKD", str(texto or "").casefold())
    return "".join(c for c in n if not unicodedata.combining(c))


def pertenece_a_grupos(nombre: str, grupos: list[str] | tuple[str, ...] | set[str]) -> bool:
    for g in grupos:
        rx = _GRUPO_PATRONES.get(g)
        if rx and rx.search(nombre):
            return True
    return False


def seleccionar_herramientas_turno(
    tools: list[dict[str, Any]],
    pedido: str,
    *,
    programacion: bool = False,
    ctx_cargado: int = 16384,
    extra_nombres: set[str] | None = None,
    modelo_compacto: bool = False,
    escritorio_activo: bool = False,
) -> list[dict[str, Any]]:
    """Selecciona un conjunto compacto y relevante sin perder acceso vía activar_herramientas."""
    compacto_8k = ctx_cargado <= 10240
    if modelo_compacto:
        limite = 14 if escritorio_activo else (12 if programacion else 10)
    else:
        limite = 14 if compacto_8k else (18 if ctx_cargado <= 16384 else 24)
    norm_p = _norm(pedido)
    palabras = set(re.findall(r"[a-z0-9_]{4,}", norm_p))
    if modelo_compacto:
        esenciales = set(_ESENCIALES_COMPACTO)
    else:
        esenciales = set(_ESENCIALES_8K if compacto_8k else _ESENCIALES_BASE)
    if escritorio_activo:
        esenciales.update(_ESENCIALES_ESCRITORIO)
        if modelo_compacto:
            esenciales.discard("web_buscar")
    # Reserva en el catálogo del turno la herramienta específica que resuelve el pedido.
    por_intencion = {
        "calidad_buscar_referencias": r"\b(referencias?|usos) (?:a |de |del )",
        "calidad_buscar_definiciones": r"\bdefinicion(?:es)? (?:de |del )",
        "calcular_exacto": r"\b(calcula|multiplica|divide|porcentaje|aritmetica)\b",
    }
    solicitadas = {nombre for nombre, patron in por_intencion.items() if re.search(patron, norm_p)}
    if "sintaxis" in norm_p:
        solicitadas.update("calidad_validar_" + lenguaje for lenguaje in ("python", "javascript", "json", "toml")
                           if re.search(r"\b" + lenguaje + r"\b", norm_p))
    extra_nombres = set(extra_nombres or ()) | solicitadas
    esenciales.update(extra_nombres)
    if programacion:
        if modelo_compacto:
            esenciales.update({
                "matick_code", "matick_code_agente", "codigo_probar", "codigo_archivo_leer",
                "codigo_cambio_aplicar", "archivo_escribir", "shell_ejecutar",
            })
        else:
            esenciales.update({
                "matick_code", "matick_code_agente", "codigo_probar", "codigo_archivo_leer",
                "codigo_revision_profunda", "codigo_cambio_aplicar", "revisar_codigo_en_equipo",
                "archivo_escribir", "archivo_editar", "shell_ejecutar",
            })

    # Detección automática de grupos especializados por intención del mensaje
    grupos_activos: list[str] = []
    if escritorio_activo:
        grupos_activos.append("escritorio")
    if re.search(r"\b(matick code|matick_code|programar|codigo|script|compilar|depurar|bug|git|repositorio|consola|terminal|diagnostico|refactor|python|javascript|typescript|csharp|java|sql|powershell)\b", norm_p):
        grupos_activos.append("codigo")
        esenciales.update({"matick_code", "matick_code_agente"})
    if re.search(r"\b(blender|3d|malla|escena|freecad|cad|pieza|parametrico)\b", norm_p):
        grupos_activos.append("diseno3d")
    if re.search(r"\b(pdf|excel|xlsx|hoja de calculo|fusiona|documento|word|docx|pptx|powerpoint|presentacion|officecli|genoffice|hermesoffice)\b", norm_p):
        grupos_activos.append("documentos")
        esenciales.add("office_cli")
    if re.search(r"\b(inventario|inventarios|insumo|insumos|suministro|suministros|salvaje|lindavista|pedido a proveedor|"
                 r"cocina caliente|sushi|reposteria|toyo|colimpsa|procampo)\b", norm_p):
        esenciales.add("inventario_salvaje")  # Gemma E2B: la herramienta de inventarios siempre visible si se habla de eso
    if re.search(r"\b(descompil|reversa|gitreverse|ingenieria inversa|clon|reconstru|\.(?:apk|aab|jar|asar|whl|pyc|exe|dll))\b", norm_p):
        grupos_activos.append("reversa")
    if re.search(r"\b(telefono|celular|movil|poco|android|reloj|apk)\b", norm_p):
        grupos_activos.append("telefono")
    if re.search(r"\b(ojo de dios|vuelo|vuelos|avion|aviones|aeronave|cctv)\b", norm_p):
        grupos_activos.append("ojo_de_dios")
    if re.search(r"\b(spotify|youtube|musi[ck]a\w*|canci[oó]n\w*|cansi[oó]n\w*|rola\w*|rolita\w*|pausa|volumen|multimedia|stems?|demucs|acestep|lyria|flow music|regg?e?a?t[oó]n|cumbia|corrido|balada|himno|norten\w*|acorde[oó]n|acordenon|beat|instrumental|voz\s+(?:con\s+)?ia|clon\w*\s+voz|crea\w*\s+voz|mezclar)\b", norm_p):
        grupos_activos.append("musica")
        esenciales.update({"musica_crear_cancion", "musica_crear_voz_ia", "musica_separar_stems"})
    if re.search(r"\b(crea|creame|crear|haz|hazme|construye|desarrolla|disena|arma|genera)\b.{0,45}\b(videojuego\w*|juego\w*|rpg|survival horror)\b", norm_p):
        grupos_activos.append("creador_juegos")
        esenciales.update({"juego_crear_videojuego", "juego_studio_listar", "juego_studio_mejorar"})
    elif re.search(r"\b(juego|jugar|partida|sudeki|age of empires|conquista|mando|xbox)\b", norm_p):
        grupos_activos.append("juegos")
    if re.search(r"\b(github|drive|conector|repositorio|commit|pull request)\b", norm_p):
        grupos_activos.append("conectores")
    if re.search(r"\b(camara|webcam|vigilancia|chequeo|barrido|foto|fotos|video|videos|carpeta|organiza|duplicados|medios)\b", norm_p):
        grupos_activos.append("multimedia")
    if re.search(r"\b(pantalla|ventana|mouse|raton|teclado|clic|app|mcp|cursor|escritorio)\b", norm_p):
        grupos_activos.extend(["escritorio", "mcp"])
        if not modelo_compacto:
            esenciales.update({"cursor_estado", "cursor_herramientas", "cursor_llamar"})
    if re.search(r"\b(navegador|google|pagina|sitio|url|http|youtube|tiktok|instagram|facebook|noticias|investiga|video)\b", norm_p):
        grupos_activos.append("web")
        esenciales.update({"navegador", "web_buscar", "web_leer"} if modelo_compacto else {"navegador", "web_investigar", "web_buscar", "web_leer"})

    desc_lim_small = 82 if modelo_compacto else (90 if compacto_8k else 115)
    if len(tools) <= limite:
        return [_compactar_schema_tool(t, desc_lim_small) for t in tools]

    preferidas = {
        "archivo_escribir", "archivo_editar", "tamano_carpeta", "ultimo_archivo",
        "abrir_archivo", "ver_imagen", "preguntar_a_carpeta", "buscar_medios",
        "camara_accion", "shell_ejecutar",
    }

    def puntaje(tool: dict[str, Any]) -> int:
        fn = tool.get("function") or {}
        nombre = str(fn.get("name") or "")
        if grupos_activos and pertenece_a_grupos(nombre, grupos_activos):
            return 100
        texto = _norm(nombre.replace("_", " ") + " " + str(fn.get("description") or "")[:360])
        hits = sum(3 for p in palabras if p in texto)
        return hits + (2 if nombre in preferidas else 0)

    reservadas: list[dict[str, Any]] = []
    restantes: list[dict[str, Any]] = []
    vistas: set[str] = set()
    for t in tools:
        nombre = str((t.get("function") or {}).get("name") or "")
        if not nombre or nombre in vistas:
            continue
        vistas.add(nombre)
        if nombre in esenciales:
            reservadas.append(t)
        else:
            restantes.append(t)

    restantes.sort(key=puntaje, reverse=True)
    if modelo_compacto and len(reservadas) > limite:
        # Prioriza herramientas del grupo activo/escritorio y las de descubrimiento bajo demanda.
        descubrimiento = {ACTIVAR_HERRAMIENTAS_NOMBRE, BUSCAR_HABILIDADES_NOMBRE, CONSULTAR_CONOCIMIENTO_NOMBRE, "leer_habilidad", "plan_tareas"}
        musica_prio = {"musica_crear_cancion", "musica_crear_voz_ia", "musica_separar_stems", "musica_studio_estado"}
        reservadas.sort(
            key=lambda t: (
                0 if ("musica" in grupos_activos and (t.get("function") or {}).get("name") in musica_prio) else
                0 if (extra_nombres and (t.get("function") or {}).get("name") in extra_nombres) else
                1 if (escritorio_activo and (t.get("function") or {}).get("name") in _ESENCIALES_ESCRITORIO) else
                2 if (grupos_activos and pertenece_a_grupos(str((t.get("function") or {}).get("name") or ""), grupos_activos)) else
                3 if (t.get("function") or {}).get("name") in descubrimiento else
                4
            )
        )
        reservadas = reservadas[:limite]
    cupo = max(0 if modelo_compacto else (2 if compacto_8k else 4), limite - len(reservadas))
    elegidas = reservadas + restantes[:cupo]
    return [_compactar_schema_tool(t, desc_lim_small) for t in elegidas]


def _sanitizar_mensajes_conteo(messages: list[Any]) -> tuple[list[Any], int]:
    """Reemplaza data-URLs de imágenes para no contar megabytes base64 como tokens de texto."""
    limpios: list[Any] = []
    imgs = 0
    for m in messages or []:
        if not isinstance(m, dict) or not isinstance(m.get("content"), list):
            limpios.append(m)
            continue
        partes_limpias = []
        for p in m["content"]:
            if isinstance(p, dict) and p.get("type") == "image_url":
                imgs += 1
                partes_limpias.append({"type": "text", "text": "[imagen]"})
            else:
                partes_limpias.append(p)
        m_c = dict(m)
        m_c["content"] = partes_limpias
        limpios.append(m_c)
    return limpios, imgs


def _contar_tokens_body(local: Any, body: dict[str, Any]) -> int:
    msgs_limpios, imgs = _sanitizar_mensajes_conteo(body.get("messages") or [])
    resumen = json.dumps(
        {"m": msgs_limpios, "t": body.get("tools") or []},
        ensure_ascii=False,
    )
    chars = len(resumen)
    tokens_img = imgs * 512
    # En producción (LocalLlamaEngine), si el paquete completo es <= 14,000 chars (~4,500 tokens),
    # estimamos directo sin hacer un POST HTTP extra a /tokenize en llama-server.
    if getattr(local, "__class__", None) is not None and local.__class__.__name__ == "LocalLlamaEngine" and chars <= 14000:
        return max(1, int(chars / 2.7)) + tokens_img
    try:
        if hasattr(local, "contar_tokens"):
            return int(local.contar_tokens(resumen)) + tokens_img
    except Exception:  # noqa: BLE001
        pass
    return max(1, int(chars / 2.6)) + tokens_img


def _inyectar_identidad_openai(msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    prefijo = (
        "[Matick Studio LM] " + rag.IDENTIDAD_MATICK_MX + " "
        "Tutear siempre a Morlet llamándolo simplemente «Mi Lord» (nunca «mi Mi Lord»). "
        "Usa tus herramientas, MCP, habilidades y memoria de forma eficiente y nunca entregues errores en inglés."
    )
    out = [dict(m) for m in msgs if isinstance(m, dict)]
    if out and out[0].get("role") == "system":
        c0 = str(out[0].get("content") or "")
        if "Mi Lord" not in c0:
            out[0]["content"] = (prefijo + "\n\n" + c0).strip()
        return out
    return [{"role": "system", "content": prefijo}, *out]


def _recortar_grupos_coherentes(msgs: list[dict[str, Any]], max_chars_msg: int) -> list[dict[str, Any]]:
    """Reduce historial desde mensajes medios preservando sistema y pares assistant(tool_calls)<->tool."""
    if len(msgs) <= 2:
        return msgs
    head = [msgs[0]] if msgs[0].get("role") == "system" else []
    rest = msgs[len(head):]
    grupos: list[list[dict[str, Any]]] = []
    i = 0
    while i < len(rest):
        m = rest[i]
        if m.get("role") == "assistant" and m.get("tool_calls"):
            g = [m]
            j = i + 1
            while j < len(rest) and rest[j].get("role") == "tool":
                g.append(rest[j])
                j += 1
            grupos.append(g)
            i = j
        else:
            grupos.append([m])
            i += 1
    while len(grupos) > 1 and sum(len(json.dumps(x, ensure_ascii=False)) for g in grupos for x in g) > max_chars_msg:
        grupos.pop(0)
    return head + [x for g in grupos for x in g]


def _compactar_tools_openai(tools: list[dict[str, Any]], pedido: str, max_tools: int, desc_limit: int) -> list[dict[str, Any]]:
    norm_p = _norm(pedido)
    palabras = set(re.findall(r"[a-z0-9_]{3,}", norm_p))
    preferidas = ("terminal", "read_file", "write_file", "patch", "search_files", "web_search", "web_extract", "memory", "skill")

    def score(t: dict[str, Any]) -> int:
        fn = t.get("function") or {}
        nom = str(fn.get("name") or "").lower()
        desc = _norm(str(fn.get("description") or "")[:300])
        pts = sum(3 for p in palabras if p in nom or p in desc)
        if any(k in nom for k in preferidas):
            pts += 5
        if nom.startswith(("mcp", "matick", "cursor")):
            pts += 2
        return pts

    ordenadas = sorted([t for t in tools if isinstance(t, dict)], key=score, reverse=True)[:max_tools]
    return [_compactar_schema_tool(t, desc_limit) for t in ordenadas]


def _recortar_extremos(texto: str, max_chars: int, etiqueta: str) -> str:
    if len(texto) <= max_chars:
        return texto
    marcador = f"\n…({etiqueta} resumido para ajustarse al contexto)\n"
    disponibles = max(0, max_chars - len(marcador))
    if not disponibles:
        return texto[:max_chars]
    inicio = int(disponibles * 0.75)
    final = disponibles - inicio
    return texto[:inicio] + marcador + (texto[-final:] if final else "")


def ajustar_payload_openai_contexto(
    local: Any,
    body: dict[str, Any],
    ctx_cargado: int,
    nivel_recorte: int = 0,
) -> tuple[dict[str, Any], bool]:
    """Ajusta messages/tools/max_tokens para caber en ctx_cargado sin disparar HTTP 400 de contexto."""
    out = dict(body)
    ctx = max(4096, int(ctx_cargado or 8192))
    msgs = _inyectar_identidad_openai(out.get("messages") if isinstance(out.get("messages"), list) else [])

    # La salida de razonamiento puede reservar 3K aunque max_tokens sea menor.
    max_sal_segura = min(1024, max(512, ctx // 8)) if nivel_recorte >= 2 else max(512, min(2048, ctx // 4))
    req_max = out.get("max_tokens")
    if not isinstance(req_max, int) or req_max <= 0 or req_max > max_sal_segura:
        out["max_tokens"] = max_sal_segura

    if nivel_recorte >= 2:
        out["reasoning_effort"] = "none"
        kwargs = out.get("chat_template_kwargs")
        if isinstance(kwargs, dict):
            out["chat_template_kwargs"] = {**kwargs, "enable_thinking": False}
    reserva = int(out.get("max_tokens") or max_sal_segura)
    if nivel_recorte < 2 and str(out.get("reasoning_effort") or "").lower() not in {"", "auto", "none", "off"}:
        reserva = max(reserva, 3072)
    margen = max(384, ctx // 32)
    max_prompt_tok = max(512, ctx - reserva - margen)
    if nivel_recorte == 1:
        max_prompt_tok = int(max_prompt_tok * 0.8)
    elif nivel_recorte >= 2:
        max_prompt_tok = int(max_prompt_tok * 0.65)

    # Compactar salidas viejas de tool si son extensas
    for idx in range(max(0, len(msgs) - 3)):
        if msgs[idx].get("role") == "tool" and isinstance(msgs[idx].get("content"), str) and len(msgs[idx]["content"]) > 1200:
            msgs[idx]["content"] = msgs[idx]["content"][:1000] + "\n…(salida resumida para cuidar contexto)"

    ultimo_user = next((str(m.get("content") or "") for m in reversed(msgs) if m.get("role") == "user"), "")
    tools = list(out.get("tools")) if isinstance(out.get("tools"), list) else []
    out["messages"] = msgs
    if tools:
        out["tools"] = tools

    tok_est = _contar_tokens_body(local, out)
    ajustado = False
    if tok_est <= max_prompt_tok and nivel_recorte == 0:
        return out, False

    ajustado = True
    # Paso 1: recorta historial antiguo coherente
    msgs = _recortar_grupos_coherentes(msgs, int(max_prompt_tok * 1.3))
    out["messages"] = msgs
    if _contar_tokens_body(local, out) <= max_prompt_tok:
        return out, True

    # Paso 2: compacta schemas de tools y reduce a las más relevantes según el presupuesto restante
    if tools:
        max_t = 3 if nivel_recorte >= 2 else (8 if (ctx <= 10240 or nivel_recorte) else 14)
        desc_lim = 40 if nivel_recorte >= 2 else (90 if (ctx <= 10240 or nivel_recorte) else 140)
        out["tools"] = _compactar_tools_openai(tools, ultimo_user, max_t, desc_lim)
        if _contar_tokens_body(local, out) <= max_prompt_tok:
            return out, True

    # Paso 3: si el system prompt del cliente externo (p. ej. Hermes con 44 skills) sigue rebasando, recorta manteniendo cabecera + final
    if msgs and msgs[0].get("role") == "system" and isinstance(msgs[0].get("content"), str):
        sys_txt = msgs[0]["content"]
        # Quita bloques largos de listas de skills de Hermes manteniendo identidad e instrucciones clave
        max_sys_chars = max(1400, int(max_prompt_tok * 1.4) - (len(json.dumps(out.get("tools") or [], ensure_ascii=False)) if out.get("tools") else 0))
        if len(sys_txt) > max_sys_chars:
            msgs[0]["content"] = _recortar_extremos(sys_txt, max_sys_chars, "catálogo del sistema")
            out["messages"] = msgs

    # Paso 4: reintento estricto preserva la petición y las herramientas recientes.
    if _contar_tokens_body(local, out) > max_prompt_tok:
        if out.get("tools") and len(out["tools"]) > (3 if nivel_recorte >= 2 else 6):
            max_t = 3 if nivel_recorte >= 2 else 6
            out["tools"] = _compactar_tools_openai(
                out["tools"], ultimo_user, max_t, 28 if nivel_recorte >= 2 else 45,
            )
        messages = [dict(m) for m in out.get("messages") or [] if isinstance(m, dict)]
        head = [messages[0]] if messages and messages[0].get("role") == "system" else []
        rest = messages[len(head):]
        user_idx = next((i for i in range(len(rest) - 1, -1, -1) if rest[i].get("role") == "user"), None)
        if user_idx is not None:
            out["messages"] = head + rest[user_idx:]

        for fraccion in (0.72, 0.52, 0.36):
            if _contar_tokens_body(local, out) <= max_prompt_tok:
                break
            current = [dict(m) for m in out.get("messages") or [] if isinstance(m, dict)]
            for mensaje in current:
                if mensaje.get("role") == "system" and isinstance(mensaje.get("content"), str):
                    mensaje["content"] = _recortar_extremos(
                        mensaje["content"], max(800, int(len(mensaje["content"]) * fraccion)),
                        "instrucciones del sistema",
                    )
                elif mensaje.get("role") == "tool" and isinstance(mensaje.get("content"), str):
                    mensaje["content"] = _recortar_extremos(
                        mensaje["content"], max(180, int(len(mensaje["content"]) * fraccion)),
                        "salida de herramienta",
                    )
            for mensaje in reversed(current):
                if mensaje.get("role") == "user" and isinstance(mensaje.get("content"), str):
                    mensaje["content"] = _recortar_extremos(
                        mensaje["content"], max(700, int(len(mensaje["content"]) * fraccion)),
                        "solicitud",
                    )
                    break
            out["messages"] = _recortar_grupos_coherentes(current, max(900, int(max_prompt_tok * 1.8)))
    return out, ajustado


def error_openai_espanol(raw_err: bytes | str) -> str:
    """Convierte errores OpenAI de llama.cpp/clientes a español mexicano claro para Mi Lord."""
    txt = raw_err.decode("utf-8", "replace") if isinstance(raw_err, (bytes, bytearray)) else str(raw_err or "")
    try:
        parsed = json.loads(txt)
        msg = str((parsed.get("error") or {}).get("message") or txt)
    except Exception:  # noqa: BLE001
        msg = txt
    m = re.search(r"request \((\d+) tokens\) exceeds the available context size \((\d+) tokens\)", msg)
    if m:
        return (
            "Mi Lord, la petición necesitaba %s tokens y el modelo está cargado con %s. "
            "El exceso puede venir de instrucciones y herramientas, no solo del historial; /compact no siempre lo reduce. "
            "Matick reintenta con un paquete más pequeño; si persiste, reduce documentos/herramientas o aumenta el contexto solo si la memoria lo permite."
            % ("{:,}".format(int(m.group(1))), "{:,}".format(int(m.group(2))))
        )
    return "Mi Lord, el motor local devolvió un error: " + codex.traducir_error_es(msg)[:400]


def ajustar_trabajo_contexto(
    local: Any,
    system_prompt: str,
    system_context: str,
    turn_context: str,
    history: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    ctx_cargado: int,
    max_output_tokens: int = 2048,
    *,
    nivel_recorte: int = 0,
    reserva_salida_tokens: int | None = None,
) -> tuple[str, str, str, list[dict[str, Any]], list[dict[str, Any]], int, bool]:
    """Ajusta el paquete de Trabajo (contextos, historial y tools) para no rebasar ctx_cargado en llama.cpp."""
    ctx = max(4096, int(ctx_cargado or 8192))
    nivel = max(0, int(nivel_recorte))
    salida_pedida = int(max_output_tokens or 2048)
    if salida_pedida <= 0:
        salida_pedida = 2048
    salida_pedida = max(512, salida_pedida)
    salida_segura = min(salida_pedida, max(512, ctx // (8 if nivel >= 2 else 4)))
    reserva_salida = max(salida_segura, int(reserva_salida_tokens or 0))
    margen = max(384, ctx // 32)
    presupuesto_prompt = max(512, ctx - reserva_salida - margen)
    if nivel == 1:
        presupuesto_prompt = int(presupuesto_prompt * 0.8)
    elif nivel >= 2:
        presupuesto_prompt = int(presupuesto_prompt * 0.65)

    sp = str(system_prompt or "")
    sc = str(system_context or "")
    tc = str(turn_context or "")
    hist = [dict(m) for m in (history or []) if isinstance(m, dict)]
    tlist = list(tools or [])

    def _medir() -> int:
        mensajes = [dict(m) for m in hist]
        if tc.strip():
            idx_user = next((i for i in range(len(mensajes) - 1, -1, -1)
                             if mensajes[i].get("role") == "user"), None)
            if idx_user is None:
                mensajes.append({"role": "user", "content": tc})
            elif isinstance(mensajes[idx_user].get("content"), str):
                mensajes[idx_user]["content"] += "\n\n" + tc
            elif isinstance(mensajes[idx_user].get("content"), list):
                mensajes[idx_user]["content"] = [
                    {"type": "text", "text": tc},
                    *mensajes[idx_user]["content"],
                ]
        return _contar_tokens_body(local, {
            "messages": [{"role": "system", "content": sp + ("\n\n" + sc if sc else "")}, *mensajes],
            "tools": tlist,
        })

    tok = _medir()
    if tok <= presupuesto_prompt:
        return sp, sc, tc, hist, tlist, salida_segura, False

    # 1. Recortar turn_context (RAG/memorias del turno)
    limites_turno = (1400, 500, 160) if nivel >= 2 else (3200, 1400, 500)
    for lim_tc in limites_turno:
        if tok <= presupuesto_prompt:
            break
        if len(tc) > lim_tc:
            tc = _recortar_extremos(tc, lim_tc, "contexto del turno")
            tok = _medir()

    # 2. Resumir salidas viejas de tool e historial antiguo manteniendo pares tool_calls/tool
    if tok > presupuesto_prompt:
        for idx in range(max(0, len(hist) - 3)):
            if hist[idx].get("role") == "tool" and isinstance(hist[idx].get("content"), str) and len(hist[idx]["content"]) > 900:
                hist[idx]["content"] = _recortar_extremos(hist[idx]["content"], 720, "salida de herramienta")
        if nivel >= 2:
            for mensaje in hist:
                if mensaje.get("role") == "tool" and isinstance(mensaje.get("content"), str) and len(mensaje["content"]) > 300:
                    mensaje["content"] = _recortar_extremos(mensaje["content"], 240, "salida de herramienta")
        hist = _recortar_grupos_coherentes(hist, max(1200, int(presupuesto_prompt * 2.2)))
        tok = _medir()

    # 3. Reducir contexto auxiliar sin eliminar el inicio ni las instrucciones finales.
    if tok > presupuesto_prompt:
        lim_sc = 1100 if nivel >= 2 else (2200 if nivel == 1 or ctx <= 10240 else 6500)
        if len(sc) > lim_sc:
            sc = _recortar_extremos(sc, lim_sc, "contexto del sistema")
            tok = _medir()

    # 4. Compactar schemas y priorizar herramientas esenciales/mencionadas en la petición.
    if tok > presupuesto_prompt and tlist:
        ultimo_u = next((str(m.get("content") or "") for m in reversed(hist) if m.get("role") == "user"), "")
        max_t = 4 if nivel >= 2 else (8 if nivel == 1 or ctx <= 10240 else 12)
        if len(tlist) > max_t:
            limite_desc = 40 if nivel >= 2 else 75
            tlist = _compactar_tools_openai(tlist, ultimo_u, max_t, limite_desc)
        else:
            limite_desc = 40 if nivel >= 2 else 75
            tlist = [_compactar_schema_tool(t, limite_desc) for t in tlist]
        tok = _medir()

    # 5. Último ajuste proporcional: también limita el prompt de sistema y el mensaje más reciente.
    for fraccion in (0.78, 0.62, 0.48, 0.36):
        if tok <= presupuesto_prompt:
            break
        sc = _recortar_extremos(sc, max(320, int(len(sc) * fraccion)), "contexto del sistema")
        tc = _recortar_extremos(tc, max(160, int(len(tc) * fraccion)), "contexto del turno")
        sp = _recortar_extremos(sp, max(1400, int(len(sp) * fraccion)), "instrucciones base")
        for mensaje in hist:
            if mensaje.get("role") == "tool" and isinstance(mensaje.get("content"), str):
                mensaje["content"] = _recortar_extremos(
                    mensaje["content"], max(180, int(len(mensaje["content"]) * fraccion)),
                    "salida de herramienta",
                )
        hist = _recortar_grupos_coherentes(hist, max(900, int(presupuesto_prompt * 1.8)))
        for mensaje in reversed(hist):
            if mensaje.get("role") == "user" and isinstance(mensaje.get("content"), str):
                mensaje["content"] = _recortar_extremos(
                    mensaje["content"], max(700, int(presupuesto_prompt * 2.5)), "solicitud",
                )
                break
        if tlist:
            ultimo_u = next((str(m.get("content") or "") for m in reversed(hist) if m.get("role") == "user"), "")
            tlist = _compactar_tools_openai(tlist, ultimo_u, 3 if nivel >= 2 else 6, 28 if nivel >= 2 else 45)
        tok = _medir()

    if tok > presupuesto_prompt:
        raise ValueError(
            "El paquete de Trabajo no cabe en el contexto del modelo aun después del recorte local "
            f"(estimación {tok} tokens; presupuesto {presupuesto_prompt})."
        )
    return sp, sc, tc, hist, tlist, salida_segura, True
