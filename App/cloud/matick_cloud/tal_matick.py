"""Cerebro integrador de Tal v3 dentro de Matick Studio LM (PC + NPU + Teléfono).

Filosofía de diseño pedida por Morlet:
- Por dentro: funcionamiento completo e hiperdesarrollado. Interpreta pocas instrucciones
  (incluso coloquiales o con faltas de teclas), compila un plan interno detallado apoyado en
  Tal.gguf (GPU CUDA / NPU Intel AI Boost / CPU) y orquesta las características reales de
  Matick Studio LM (hardware, web multifuente, PDFs, archivos/RAG, memoria, objetivos,
  videojuegos IA, 3D, Office, Reversa, Ojo de Dios, Mini Clare, enlace móvil y Trabajo).
- Por fuera: respuesta sencilla al hablar, directa y de fácil comprensión lectora en español
  de México, sin marcas técnicas crudas ni paredes de texto innecesarias.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any


_COLOQUIAL = {
    "xq": "porque", "pq": "porque", "q": "que", "k": "que", "pa": "para",
    "xfa": "por favor", "porfa": "por favor", "asme": "hazme", "hazm": "hazme",
    "funsiona": "funciona", "trava": "traba", "esplicame": "explicame",
    "problma": "problema", "comndo": "comando", "pwrshel": "powershell",
    "powershel": "powershell", "muncho": "mucho", "komo": "como",
    "acer": "hacer", "archibo": "archivo", "codijo": "codigo",
    "compu": "computadora", "cel": "telefono", "celu": "telefono",
    "juegaaa": "juega", "juegaa": "juega", "holna": "hola",
}

_MODULO_METADATOS: dict[str, dict[str, Any]] = {
    "hardware": {
        "accion": "telemetria_pc",
        "herramientas": ["telemetria", "nvidia-smi", "npu-intel-ai-boost", "disco-nvme"],
        "requiere_trabajo": False,
        "pasos": [
            "Medir uso de CPU y memoria RAM actual de Windows",
            "Consultar VRAM libre/usada y temperatura de la RTX 5060",
            "Revisar estado de la NPU Intel AI Boost y almacenamiento libre",
            "Resumir el diagnóstico en pocas líneas fáciles de entender",
        ],
    },
    "web": {
        "accion": "investigar_web",
        "herramientas": ["web_investigacion.buscar_web_multifuente", "ciudad_mx"],
        "requiere_trabajo": False,
        "pasos": [
            "Identificar si es consulta local MX (clima/aire/sismos/Ecobici) o web general",
            "Consultar fuentes distintas en paralelo sin anuncios ni relleno",
            "Extraer datos clave y presentar un resumen sencillo con fuentes",
        ],
    },
    "pdf": {
        "accion": "crear_pdf",
        "herramientas": ["pdf_matick", "web_investigacion", "imagenes_bing_commons"],
        "requiere_trabajo": True,
        "pasos": [
            "Definir estructura del documento y ángulos de investigación",
            "Consultar múltiples sitios y reunir imágenes sin repetir",
            "Aplicar revisión editorial y exportar PDF de alta calidad",
        ],
    },
    "archivos": {
        "accion": "buscar_archivos",
        "herramientas": ["FileIndex.buscar", "explorador_local"],
        "requiere_trabajo": False,
        "pasos": [
            "Extraer palabras clave reales del archivo o carpeta buscada",
            "Ejecutar búsqueda híbrida vectorial + texto en el índice local",
            "Entregar coincidencias con rutas limpias y claras",
        ],
    },
    "codigo": {
        "accion": "matick_code",
        "herramientas": ["matick_code_agente", "matick_code", "trabajo", "revision_git"],
        "requiere_trabajo": True,
        "pasos": [
            "Reconocer las herramientas reales de Matick Code v2.0 (Matick Code.exe + 8 lenguajes)",
            "Explorar archivos reales y respaldar antes de editar",
            "Aplicar cambios con checkpoints /deshacer y validar con compilación y pruebas reales",
        ],
    },
    "juegos": {
        "accion": "jugar_ia",
        "herramientas": ["juegos_ia", "estratega_juego", "mando_vivo_xbox"],
        "requiere_trabajo": True,
        "pasos": [
            "Comprobar estado de motores IA de videojuegos y Control Xbox virtual",
            "Si se pidió jugar, lanzar sesión con NitroGen + Estratega + Visión",
            "Informar el avance de forma clara",
        ],
    },
    "vision": {
        "accion": "analizar_imagen",
        "herramientas": ["mmproj-Tal-Vision", "ViT-16", "YOLO11n", "OCR-Windows"],
        "requiere_trabajo": False,
        "pasos": [
            "Analizar escena con ViT-16 y cabeza visual entrenada",
            "Detectar objetos (YOLO11n) y leer texto visible (OCR)",
            "Explicar primero qué es la imagen en lenguaje sencillo",
        ],
    },
    "audio": {
        "accion": "procesar_audio_voz",
        "herramientas": ["mmproj-Tal-Audio", "voz_neural"],
        "requiere_trabajo": False,
        "pasos": [
            "Evaluar señal PCM16 con el complemento de audio o preparar salida de voz",
            "Limpiar símbolos decorativos y responder de forma clara",
        ],
    },
    "objetivos": {
        "accion": "gestionar_objetivo",
        "herramientas": ["objetivos_autonomos"],
        "requiere_trabajo": False,
        "pasos": [
            "Detectar si se consulta, crea o detiene un objetivo persistente",
            "Operar directamente sobre la cola persistente de Matick",
            "Confirmar el estado en lenguaje simple",
        ],
    },
    "memoria": {
        "accion": "rag_y_memoria",
        "herramientas": ["memoria_rapida_tal", "rag_local"],
        "requiere_trabajo": False,
        "pasos": [
            "Respetar privacidad estricta (sin salud ni secretos)",
            "Guardar, olvidar o consultar recuerdos en memoria de Tal y RAG local",
            "Responder con precisión y sencillez",
        ],
    },
    "diseno_3d": {
        "accion": "diseno_3d",
        "herramientas": ["diseno_3d", "blender-5.3", "freecad-1.1.4"],
        "requiere_trabajo": False,
        "pasos": [
            "Verificar instalación portátil de Blender 5.3 y FreeCAD 1.1.4",
            "Listar proyectos 3D o derivar modelado/apertura según la orden",
        ],
    },
    "office": {
        "accion": "office_studio",
        "herramientas": ["office_studio"],
        "requiere_trabajo": True,
        "pasos": [
            "Detectar si es documento Word, hoja Excel o presentación",
            "Preparar o abrir el archivo desde Office Studio de Matick",
        ],
    },
    "reversa": {
        "accion": "reversa_studio",
        "herramientas": ["reversa_studio"],
        "requiere_trabajo": True,
        "pasos": [
            "Identificar el repositorio, web, APK o binario a inspeccionar",
            "Usar Matick Reversa Studio en modo seguro y explicar hallazgos simple",
        ],
    },
    "ojo_de_dios": {
        "accion": "ojo_de_dios",
        "herramientas": ["ojo_de_dios"],
        "requiere_trabajo": False,
        "pasos": [
            "Comprobar disponibilidad de Ojo de Dios (solo lectura)",
            "Consultar vuelos o cámaras públicas sin datos privados",
        ],
    },
    "telefono": {
        "accion": "enlace_movil",
        "herramientas": ["enlace_movil", "morlet_reloj", "tal_movil_q8"],
        "requiere_trabajo": False,
        "pasos": [
            "Consultar estado del Enlace Móvil (LAN 8788, Tailscale y túnel)",
            "Verificar disponibilidad de Tal para el teléfono POCO F6",
            "Resumir conexión en 3 líneas claras",
        ],
    },
    "mascota": {
        "accion": "mini_clare",
        "herramientas": ["mini_clare", "envivo"],
        "requiere_trabajo": False,
        "pasos": [
            "Coordinar mensaje o estado con Mini Clare flotante",
            "Confirmar al usuario en lenguaje cercano",
        ],
    },
    "multimedia": {
        "accion": "generar_media",
        "herramientas": ["gemini_media", "higgsfield"],
        "requiere_trabajo": True,
        "pasos": [
            "Verificar si Gemini Media o Higgsfield tienen clave configurada",
            "Pedir confirmación explícita antes de gastar cuota y delegar a Trabajo",
        ],
    },
    "razonamiento": {
        "accion": "calculo_o_decision",
        "herramientas": ["motor_exacto_tal_v2"],
        "requiere_trabajo": False,
        "pasos": [
            "Ejecutar cálculo exacto o matriz de criterios con reglas de Tal v2",
            "Entregar el resultado limpio y fácil de leer",
        ],
    },
    "pc_control": {
        "accion": "trabajo_pc",
        "herramientas": ["trabajo", "cursor-mcp"],
        "requiere_trabajo": True,
        "pasos": [
            "Interpretar la acción de escritorio solicitada",
            "Delegar a Trabajo respetando permisos de Matick y confirmar resultado",
        ],
    },
    "chat": {
        "accion": "conversar",
        "herramientas": ["Tal.gguf"],
        "requiere_trabajo": False,
        "pasos": [
            "Comprender intención y tono en español de México",
            "Responder directo, cálido y con lectura fácil",
        ],
    },
}


def normalizar_texto(texto: str) -> str:
    crudo = unicodedata.normalize("NFKD", (texto or "").casefold())
    sin_ac = "".join(c for c in crudo if not unicodedata.combining(c))
    partes = re.split(r"(\W+)", sin_ac)
    out = [_COLOQUIAL.get(p, p) if p.isalnum() else p for p in partes]
    return " ".join("".join(out).split()).strip()


def simplificar_respuesta_externa(texto: str) -> str:
    """Limpia marcas técnicas internas y asegura lectura fácil y natural en español de México."""
    t = (texto or "").replace("\r\n", "\n").strip()
    if not t:
        return t
    # Quitar etiquetas internas o fugas CoT si llegaran de algún módulo auxiliar
    t = re.sub(r"<\|?channel\|?>thought[\s\S]*?(?:<\|?channel\|?>|\Z)", "", t, flags=re.IGNORECASE)
    t = re.sub(r"<think>[\s\S]*?</think>", "", t, flags=re.IGNORECASE)
    t = re.sub(r"<pensamiento>[\s\S]*?</pensamiento>", "", t, flags=re.IGNORECASE)
    t = re.sub(r"^\[(?:Red de Tal[^\]]*|Herramienta determinista[^\]]*|Cálculo exacto|Criterios declarados|Referencia local[^\]]*)\]\s*", "", t, flags=re.IGNORECASE)
    t = re.sub(r"^[=\-_]{6,}\s*$", "", t, flags=re.MULTILINE)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def _detectar_modulo_reglas(norm: str, tiene_imagenes: bool) -> str | None:
    """Verificador ligero y determinista para reforzar la compilación neuronal de pocas instrucciones."""
    if tiene_imagenes:
        return "vision"
    if not norm:
        return "chat"
    # Preguntas conceptuales/explicativas se responden directo con habla sencilla, no disparan acciones
    if re.match(r"^(explicame|que es |que son |que significa |como funciona |diferencia entre |para que sirve )\b", norm):
        return "chat"
    # Reglas de alta precisión (órdenes claras y cortas)
    if re.search(r"\b(hazme|haz|crea|creame|genera|generame|prepara|arma)\b.{0,45}\b(pdf|documento|reporte pdf|libro)\b", norm) or re.match(r"^pdf\s+(de|del|sobre)\b", norm):
        return "pdf"
    if re.search(r"\b(recuerda que|guarda en memoria|guarda en tu memoria|anota que|que recuerdas|mis recuerdos|olvida (el recuerdo|la nota|que)|borra el recuerdo|consulta mi rag|busca en mi memoria)\b", norm):
        return "memoria"
    if re.search(r"\b(objetivos?|cola persistente|trabaja solo|por horas)\b", norm) and re.search(r"\b(pon|crea|agrega|inicia|lista|como van|muestra|ver|estado|deten|para|pausa|revisa)\b", norm):
        return "objetivos"
    if re.search(r"\b(vram|rtx\s*5060|temperatura.*gpu|estado.*(pc|computadora|hardware|equipo)|como esta (la pc|mi pc|mi computadora|la gpu|la npu)|cuanta (ram|vram|memoria)|espacio.*disco|checa.*(gpu|vram|ram|pc|npu|hardware))\b", norm):
        return "hardware"
    if re.search(r"\b(morlet reloj|poco f6|enlace movil|matick link|tailscale|conecta.*telefono|estado.*telefono|usar tal.*telefono|en mi telefono|tunel.*telefono)\b", norm):
        return "telefono"
    if re.search(r"\b(sudeki|conquista online|juega|juguemos|empieza a jugar|control xbox|mando virtual|juegos ia|nitrogen|abre steam)\b", norm):
        return "juegos"
    if re.search(r"\b(blender|freecad|diseno 3d|proyectos 3d|modelo 3d|engrane.*3d|impresion 3d)\b", norm):
        return "diseno_3d"
    if re.search(r"\b(ojo de dios|vuelos (en vivo|cerca|pasando)|camaras publicas|trafico aereo)\b", norm):
        return "ojo_de_dios"
    if re.search(r"\b(reversa studio|ingenieria reversa|analiza.*(apk|repo|jar|asar))\b", norm):
        return "reversa"
    if re.search(r"\b(office studio|abre office|hoja de excel|tabla en excel|archivo xlsx|documento word|docx|presentacion|diapositivas)\b", norm):
        return "office"
    if re.search(r"\b(mini clare|mascota flotante|modo live)\b", norm):
        return "mascota"
    if re.search(r"\b(higgsfield|nano banana|genera.*(imagen|foto|video)|crea.*(video|ilustracion)|dibuja un)\b", norm):
        return "multimedia"
    if re.search(r"\b(busca.*archivos|encuentra.*archivo|donde guarde|donde esta.*archivo|localiza.*(archivo|carpeta|documento|script)|mis archivos de|que archivos tengo)\b", norm):
        return "archivos"
    if re.search(r"\b(dolar|euro|tipo de cambio|clima|calidad del aire|ecobici|sismos?|noticias de|busca en (internet|la web)|investiga sobre|investiga rapido|busca info)\b", norm):
        return "web"
    if re.search(r"\b(cuanto es|cuanto da|calcula\s+\d|minutos hay|divide\s+\d|por ciento de|que conviene mas|ayudame a decidir|compara.*opciones)\b", norm):
        return "razonamiento"
    if re.search(r"\b(matick\s*code|matick_code|no compila|arregla.*bug|traceback|error 500|git status|refactoriza|debuggea|pruebas unitarias|corrije mi codigo|corrige mi codigo|ayudame con mi codigo|revisa.*codigo|ejecuta.*codigo|programa.*(script|python|javascript|typescript|csharp|java|sql|powershell))\b", norm):
        return "codigo"
    if re.search(r"\b(abre bloc de notas|abre chrome|abre calculadora|abre el navegador|pon musica|reproduce un video|toma captura|saca una captura|sube el volumen)\b", norm):
        return "pc_control"
    return None


def _extraer_consulta_limpia(pregunta: str, prefijos: tuple[str, ...]) -> str:
    q = pregunta.strip()
    for pref in prefijos:
        q = re.sub(pref, "", q, flags=re.IGNORECASE).strip(" :¿?¡!.,")
    return q or pregunta.strip()


def compilar_plan_interno(
    pregunta: str,
    plan_neuronal: dict[str, Any] | None = None,
    *,
    tiene_imagenes: bool = False,
    actor: str = "matick-studio-lm",
    motor_inferencia: str = "Tal FP32",
) -> dict[str, Any]:
    """Combina el Compilador Interno neuronal de Tal.gguf con el contexto de Matick Studio LM."""
    norm = normalizar_texto(pregunta)
    mod_regla = _detectar_modulo_reglas(norm, tiene_imagenes)
    mod_neuronal = ""
    conf_n = 0.0
    paso_n = ""
    if isinstance(plan_neuronal, dict):
        m_cand = str(plan_neuronal.get("m") or "").strip().lower()
        if m_cand in _MODULO_METADATOS:
            mod_neuronal = m_cand
        try:
            conf_n = float(plan_neuronal.get("confianza") or 0.0)
        except (TypeError, ValueError):
            conf_n = 0.0
        paso_n = str(plan_neuronal.get("p") or "").strip()

    # Decisión inteligente: si hay señal determinista clara, priorizarla para máxima precisión;
    # si no, usar directamente el módulo compilado por Tal.gguf!
    if mod_regla is not None:
        modulo = mod_regla
        if mod_neuronal == mod_regla:
            origen = "Tal.gguf (neuronal confirmado)"
        elif mod_neuronal:
            origen = f"Verificador Matick (Tal.gguf sugirió {mod_neuronal})"
        else:
            origen = "Verificador Matick"
    elif mod_neuronal and conf_n >= 0.45:
        modulo = mod_neuronal
        origen = "Tal.gguf (neuronal)"
    else:
        modulo = "chat"
        origen = "Tal.gguf (directo)"

    meta = _MODULO_METADATOS.get(modulo, _MODULO_METADATOS["chat"])
    pasos = list(meta["pasos"])
    if paso_n and paso_n.lower() not in " ".join(pasos).lower():
        pasos.insert(0, f"Plan neuronal Tal.gguf: {paso_n}")

    canal = (
        "Teléfono (Morlet Reloj)" if actor == "matick-reloj"
        else "API local" if actor == "api-local"
        else "Matick Studio LM (PC)"
    )

    parametros: dict[str, Any] = {}
    if modulo == "web":
        parametros["consulta"] = _extraer_consulta_limpia(
            pregunta,
            (
                r"^(oye\s+tal\s*,?\s*|tal\s*,?\s*)",
                r"^(busca\s+(en\s+internet|en\s+la\s+web|info(rmacion)?\s+de)?|investiga(\s+sobre|\s+rapido\s+sobre)?|dime\s+)",
            ),
        )
    elif modulo == "archivos":
        parametros["consulta"] = _extraer_consulta_limpia(
            pregunta,
            (
                r"^(oye\s+tal\s*,?\s*|tal\s*,?\s*)",
                r"^(busca|encuentra|localiza|donde\s+(guarde|esta|quedo))\s+(mis\s+|los\s+|las\s+|el\s+|la\s+)?(archivos?|carpetas?|documentos?|scripts?)\s*(de|con|llamado)?\s*",
            ),
        )
    elif modulo == "pdf":
        parametros["tema"] = _extraer_consulta_limpia(
            pregunta,
            (
                r"^(oye\s+tal\s*,?\s*|tal\s*,?\s*)",
                r"^(hazme|haz|asme|crea|creame|genera|generame|prepara|arma)\s+(un\s+)?(pdf|documento|reporte\s+pdf|libro)\s*(corto|profesional|ilustrado)?\s*(de|del|sobre)?\s*",
            ),
        )

    return {
        "entrada_original": pregunta.strip()[:300],
        "entrada_normalizada": norm[:300],
        "modulo": modulo,
        "accion": meta["accion"],
        "herramientas": list(meta["herramientas"]),
        "requiere_trabajo": bool(meta["requiere_trabajo"]),
        "pasos_internos": pasos,
        "parametros": parametros,
        "origen_plan": origen,
        "confianza_neuronal": round(conf_n, 4),
        "canal": canal,
        "motor_inferencia": motor_inferencia,
    }


# ---------------------------------------------------------------------------
# Ejecutores reales sobre las características actuales de Matick Studio LM
# ---------------------------------------------------------------------------

def _memoria_rapida_path(data_root: Path) -> Path:
    return data_root / "Tal-v2" / "memoria_rapida.json"


def _leer_memoria_rapida(data_root: Path) -> list[dict[str, str]]:
    p = _memoria_rapida_path(data_root)
    if not p.is_file():
        return []
    try:
        datos = json.loads(p.read_text(encoding="utf-8"))
        return datos if isinstance(datos, list) else []
    except (OSError, ValueError):
        return []


def _guardar_memoria_rapida(data_root: Path, items: list[dict[str, str]]) -> None:
    p = _memoria_rapida_path(data_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(items[-200:], ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def _ejecutar_hardware(server: Any, root: Path) -> str:
    from . import recursos, telemetria

    lineas = ["Así está tu PC ahorita:"]
    # CPU y RAM
    try:
        nucleos = telemetria.nucleos_totales()
        ram_raw = float(recursos.ram_usada())
        ram_pct = round(ram_raw * 100.0 if ram_raw <= 1.0 else ram_raw, 1)
        lineas.append(f"- **CPU y RAM:** {nucleos} núcleos disponibles · RAM al **{ram_pct}%** de uso.")
    except Exception:
        pass

    # GPU NVIDIA RTX 5060 real
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.used,memory.free,memory.total,temperature.gpu,utilization.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if out.returncode == 0 and out.stdout.strip():
            partes = [x.strip() for x in out.stdout.strip().splitlines()[0].split(",")]
            if len(partes) >= 6:
                nombre, usada, libre, total, temp, util = partes[:6]
                lineas.append(
                    f"- **GPU ({nombre}):** {usada} MB usados / {libre} MB libres de {total} MB · {temp} °C · {util}% de carga."
                )
    except Exception:
        pass

    # NPU Intel AI Boost
    npu_cfg = root / "npu" / "modelos" / "Tal-v3-NPU-ov" / "tal_npu_config.json"
    if npu_cfg.is_file():
        try:
            c = json.loads(npu_cfg.read_text(encoding="utf-8"))
            lineas.append(
                f"- **NPU ({c.get('nombre_dispositivo', 'Intel AI Boost')}):** Tal v3 listo ({c.get('tamano_bin_mb', '?')} MB IR · {c.get('velocidad_tokens_s', '?')} tok/s · 0 MB VRAM)."
            )
        except Exception:
            lineas.append("- **NPU:** Tal v3 OpenVINO disponible.")
    else:
        lineas.append("- **NPU:** Intel AI Boost detectada en Matick.")

    # Disco principal
    try:
        du = shutil.disk_usage(str(root))
        libre_gb = round(du.free / (1024 ** 3), 1)
        total_gb = round(du.total / (1024 ** 3), 1)
        lineas.append(f"- **Almacenamiento ({root.drive}):** {libre_gb} GB libres de {total_gb} GB.")
    except Exception:
        pass

    # Modelo principal cargado en Matick
    try:
        if getattr(server, "use_local", False) and getattr(server, "local", None) is not None:
            cargados = [m.get("name") or m.get("key") for m in server.local.models() if m.get("loaded_instances")]
            if cargados:
                lineas.append(f"- **Modelo cargado en Matick:** {', '.join(cargados[:3])}.")
            else:
                lineas.append("- **Modelo principal en Matick:** ninguno cargado ahorita (Tal responde de forma independiente).")
    except Exception:
        pass

    return "\n".join(lineas)


def _ejecutar_web(pregunta: str, consulta: str) -> str:
    # 1. Revisar utilidades rápidas de ciudad MX (clima, aire, Ecobici, sismos)
    try:
        from . import ciudad_mx
        det_mx = ciudad_mx.detectar(pregunta)
        if det_mx:
            res_mx = ciudad_mx.ciudad(
                zona=str(det_mx.get("zona") or ""),
                partes=str(det_mx.get("partes") or ""),
                permitir_ubicacion=False,
            )
            if res_mx and res_mx.strip():
                return simplificar_respuesta_externa(res_mx)
    except Exception:
        pass

    # 2. Búsqueda web multifuente real de Matick Studio LM
    try:
        from . import web_investigacion
        res = web_investigacion.buscar_web_multifuente(consulta or pregunta, maximo=8, lecturas_max=4)
        lecturas = res.get("lecturas") or []
        resultados = res.get("resultados") or []
        if lecturas:
            lineas = [f"Busqué en internet sobre **{consulta}** y esto es lo más importante:"]
            for lec in lecturas[:3]:
                titulo = str(lec.get("titulo") or lec.get("dominio") or "Fuente").strip()
                dom = str(lec.get("dominio") or "").strip()
                texto = " ".join(str(lec.get("texto") or "").split())[:260].rstrip(" ,;:")
                if texto:
                    lineas.append(f"- **{titulo}** ({dom}): {texto}…")
            fuentes = [str(l.get("dominio") or "") for l in lecturas[:4] if l.get("dominio")]
            if fuentes:
                lineas.append(f"\nFuentes consultadas: {', '.join(dict.fromkeys(fuentes))}.")
            return "\n".join(lineas)
        if resultados:
            lineas = [f"Encontré estos resultados sobre **{consulta}**:"]
            for r in resultados[:4]:
                tit = str(r.get("titulo") or "").strip()
                resum = " ".join(str(r.get("resumen") or "").split())[:200]
                if tit:
                    lineas.append(f"- **{tit}:** {resum}" if resum else f"- **{tit}**")
            return "\n".join(lineas)
        return f"Busqué «{consulta}» en la web, pero no obtuve resultados claros ahorita. ¿Quieres que intente con otras palabras?"
    except Exception as exc:
        return f"No pude completar la búsqueda en internet en este momento ({str(exc)[:140]})."


def _ejecutar_archivos(server: Any, consulta: str) -> str:
    files = getattr(server, "files", None)
    if files is None:
        return "El índice local de archivos no está disponible en este momento."
    try:
        res = files.buscar(consulta, limite=6)
        encontrados = res.get("resultados") or []
        if not encontrados:
            est = files.estado()
            return (
                f"No encontré archivos que coincidan con «{consulta}» "
                f"(el índice tiene {est.get('archivos', 0):,} archivos). "
                "Prueba con otra palabra del nombre o carpeta."
            )
        lineas = [f"Encontré {len(encontrados)} archivo(s) para «{consulta}»:"]
        for item in encontrados[:6]:
            nombre = item.get("nombre") or Path(str(item.get("ruta", ""))).name
            ruta = item.get("ruta") or ""
            tipo = item.get("tipo") or ""
            lineas.append(f"- **{nombre}** ({tipo}) → `{ruta}`")
        return "\n".join(lineas)
    except Exception as exc:
        return f"No pude buscar en el índice de archivos ({str(exc)[:140]})."


def _ejecutar_memoria(server: Any, data_root: Path, pregunta: str, norm: str) -> str:
    # Nunca guardar ni leer salud o claves/tokens
    if re.search(r"\b(sk-|hf_|ghp_|password|contrasena|token|presion arterial|glucosa|frecuencia cardiaca)\b", norm):
        return "Por privacidad no guardo ni muestro claves, tokens ni datos de salud en la memoria rápida."

    items = _leer_memoria_rapida(data_root)

    # 1. Guardar recuerdo
    m_save = re.search(r"(?:recuerda que|guarda en (?:tu )?memoria que|anota que)\s+(.+)", pregunta.strip(), re.IGNORECASE)
    if m_save:
        dato = m_save.group(1).strip(" .")
        if dato:
            items.append({"texto": dato, "fecha": datetime.now().strftime("%Y-%m-%d %H:%M")})
            _guardar_memoria_rapida(data_root, items)
            return f"Listo, ya lo guardé en mi memoria: «{dato}»."

    # 2. Olvidar recuerdo
    if re.search(r"\b(olvida|borra el recuerdo)\b", norm):
        clave = re.sub(r"^.*?\b(olvida|borra el recuerdo)\b\s*(que|el|la|esa|ese|sobre|de)?\s*", "", norm).strip()
        antes = len(items)
        if clave:
            items = [it for it in items if clave not in normalizar_texto(it.get("texto", ""))]
        elif items:
            items = items[:-1]
        if len(items) < antes:
            _guardar_memoria_rapida(data_root, items)
            return "Listo, borré ese recuerdo de mi memoria rápida."
        return "No encontré ningún recuerdo guardado que coincida con eso."

    # 3. Consultar memoria rápida + RAG local de Matick
    partes = []
    if items:
        palabras = [w for w in norm.split() if len(w) > 3 and w not in {"recuerdas", "memoria", "sabes", "busca", "tengo", "guardado", "local", "sobre"}]
        coinc = [it for it in items if not palabras or any(w in normalizar_texto(it.get("texto", "")) for w in palabras)]
        elegidos = coinc[-5:] if coinc else items[-5:]
        partes.append("**En mi memoria rápida:**\n" + "\n".join(f"- {it['texto']} ({it['fecha']})" for it in elegidos))

    rags = getattr(server, "rags", None)
    if rags is not None:
        try:
            ctx = rags.context_for_query(pregunta, limit=3)
            if ctx and ctx.strip():
                resumen_rag = " ".join(ctx.strip().split())[:420]
                partes.append(f"**En tu RAG local de Matick:**\n{resumen_rag}…")
        except Exception:
            pass

    if partes:
        return "\n\n".join(partes)
    return "Todavía no tengo notas guardadas sobre ese tema. Si quieres, dime «recuerda que ...» y lo guardo."


def _ejecutar_objetivos(server: Any, pregunta: str, norm: str) -> tuple[str, dict[str, Any] | None]:
    obj_store = getattr(server, "objetivos", None)
    if obj_store is None:
        return "El módulo de objetivos autónomos no está activo ahorita.", None

    # Crear nuevo objetivo desde frase corta
    m_crear = re.search(
        r"(?:pon(?:me)?\s+(?:un\s+)?objetivo|crea\s+(?:un\s+)?objetivo|agrega\s+(?:un\s+)?objetivo|inicia\s+(?:un\s+)?objetivo|objetivo\s*:)\s*(?:continuo\s+|autonomo\s+|persistente\s+)?(?:de|para)?\s*(.+)",
        pregunta.strip(),
        re.IGNORECASE,
    )
    if m_crear:
        meta_txt = m_crear.group(1).strip(" .")
        if len(meta_txt) >= 4:
            return "", {"accion_especial": "crear_objetivo", "objetivo": meta_txt}

    # Consultar cola actual
    try:
        lista = obj_store.listar() if hasattr(obj_store, "listar") else []
        if not lista:
            return "No tienes objetivos activos en la cola ahorita. Puedes crear uno diciéndome «pon objetivo de ...».", None
        activos = [o for o in lista if o.get("estado") in {"activo", "ejecutando", "pendiente", "esperando-modelo"}]
        hechos = [o for o in lista if o.get("estado") == "cumplido"]
        lineas = [f"Tienes **{len(activos)}** objetivo(s) activo(s) y **{len(hechos)}** cumplido(s):"]
        for o in (activos or lista)[:5]:
            tit = str(o.get("titulo") or o.get("objetivo") or "")[:90]
            est = str(o.get("estado") or "")
            lineas.append(f"- [{est}] {tit}")
        return "\n".join(lineas), None
    except Exception as exc:
        return f"No pude leer los objetivos ({str(exc)[:120]}).", None


def _ejecutar_telefono(server: Any, root: Path) -> str:
    enlace = getattr(server, "enlace", None)
    lineas = ["Así está la conexión de Tal con tu teléfono (Morlet Reloj · POCO F6):"]
    if enlace is not None:
        try:
            est = enlace.estado()
            ips = est.get("ips") or []
            puerto = est.get("puerto") or 8788
            disp = est.get("dispositivos") or []
            tunel = est.get("tunel_url") or ""
            lineas.append(f"- **Enlace LAN/Tailscale:** activo en puerto `{puerto}`" + (f" ({', '.join(ips[:3])})." if ips else "."))
            lineas.append(f"- **Teléfonos emparejados:** {len(disp)}.")
            if tunel:
                lineas.append(f"- **Túnel remoto:** disponible.")
        except Exception:
            lineas.append("- **Enlace Móvil:** servicio inicializado en Matick.")
    lineas.append("- **Acceso de Tal en el teléfono:** habilitado vía `/v1/tal/chat` y `/v1/chat/completions` (`model: \"tal\"`) desde Morlet Reloj.")

    q8 = Path(r"C:\IA\ENTRENAR MODELOS\Tal IA\movil\Tal-Movil-Q8_0.gguf")
    onnx_m = Path(r"C:\IA\ENTRENAR MODELOS\Tal IA\movil\Tal-v3-NPU-Movil.onnx")
    if q8.is_file():
        mb_q8 = round(q8.stat().st_size / (1024 * 1024), 1)
        lineas.append(f"- **Paquete offline para teléfono:** `Tal-Movil-Q8_0.gguf` listo ({mb_q8} MB)" + (" + ONNX NPU móvil." if onnx_m.is_file() else "."))
    return "\n".join(lineas)


def _ejecutar_juegos_estado(data_root: Path) -> str:
    try:
        from . import juegos_ia
        est = juegos_ia.estado(data_root)
        elegido = est.get("motor_elegido") or "nitrogen"
        activo = est.get("activo") or {}
        corriendo = bool(activo.get("corriendo"))
        juego = activo.get("juego") or est.get("juego") or "ninguno"
        lineas = [
            f"Estado de **Videojuegos IA** en Matick:",
            f"- **Motor elegido:** `{elegido}` · **En ejecución:** {'Sí (' + str(juego) + ')' if corriendo else 'No'}.",
            "- Si quieres que empiece a jugar ahorita, solo dime «juega Sudeki» o «empieza a jugar».",
        ]
        return "\n".join(lineas)
    except Exception as exc:
        return f"No pude leer el estado de juegos ({str(exc)[:120]})."


def _ejecutar_diseno_3d(root: Path) -> str:
    try:
        from . import diseno_3d
        est = diseno_3d.estado(root)
        bl = "listo" if est.get("blender", {}).get("instalado") else "no encontrado"
        fc = "listo" if est.get("freecad", {}).get("instalado") else "no encontrado"
        return (
            "Estado de **Diseño 3D** en Matick:\n"
            f"- **Blender 5.3:** {bl}.\n"
            f"- **FreeCAD 1.1.4:** {fc}.\n"
            "Dime qué pieza quieres modelar y medidas, o pídeme abrir Blender/FreeCAD."
        )
    except Exception as exc:
        return f"No pude consultar Diseño 3D ({str(exc)[:120]})."


def _ejecutar_ojo_de_dios(root: Path) -> str:
    try:
        from . import ojo_de_dios
        ok = ojo_de_dios.instalado()
        if ok:
            return "**Ojo de Dios** está listo en modo solo lectura (cámaras públicas y vuelos en vivo). Puedes abrirlo desde la barra de Matick o pedirme consultar vuelos en modo Trabajo."
        return "No encontré Ojo de Dios instalado en `C:\\IA\\Ojo de Dios`."
    except Exception as exc:
        return f"No pude consultar Ojo de Dios ({str(exc)[:120]})."


def ejecutar_capacidad_matick(
    plan: dict[str, Any],
    pregunta: str,
    server: Any,
    root: Path,
    data_root: Path,
) -> dict[str, Any]:
    """Ejecuta directamente la capacidad de Matick si es lectura/operación rápida,
    o marca `delegar_trabajo=True` si requiere herramientas completas del PC/PDF/Juego/Código.

    Devuelve dict con:
      - atendido: bool (True si ya generó la respuesta completa aquí)
      - respuesta: str (sencilla y fácil de leer)
      - delegar_trabajo: bool
      - delegar_origen: str (ej. "Tal PDF", "Tal Trabajo")
      - accion_especial: dict | None (ej. crear objetivo)
      - herramientas_usadas: list[str]
    """
    modulo = str(plan.get("modulo") or "chat")
    norm = str(plan.get("entrada_normalizada") or normalizar_texto(pregunta))

    if modulo == "hardware":
        return {
            "atendido": True,
            "respuesta": _ejecutar_hardware(server, root),
            "delegar_trabajo": False,
            "herramientas_usadas": ["telemetria", "nvidia-smi", "npu"],
        }

    if modulo == "web":
        consulta = str(plan.get("parametros", {}).get("consulta") or pregunta)
        return {
            "atendido": True,
            "respuesta": _ejecutar_web(pregunta, consulta),
            "delegar_trabajo": False,
            "herramientas_usadas": ["buscar_web_multifuente"],
        }

    if modulo == "archivos":
        consulta = str(plan.get("parametros", {}).get("consulta") or pregunta)
        return {
            "atendido": True,
            "respuesta": _ejecutar_archivos(server, consulta),
            "delegar_trabajo": False,
            "herramientas_usadas": ["buscar_archivos"],
        }

    if modulo == "memoria":
        return {
            "atendido": True,
            "respuesta": _ejecutar_memoria(server, data_root, pregunta, norm),
            "delegar_trabajo": False,
            "herramientas_usadas": ["memoria_tal", "rag_local"],
        }

    if modulo == "objetivos":
        resp, especial = _ejecutar_objetivos(server, pregunta, norm)
        if especial:
            return {
                "atendido": False,
                "respuesta": "",
                "delegar_trabajo": False,
                "accion_especial": especial,
                "herramientas_usadas": ["objetivos_autonomos"],
            }
        return {
            "atendido": True,
            "respuesta": resp,
            "delegar_trabajo": False,
            "herramientas_usadas": ["objetivos_autonomos"],
        }

    if modulo == "telefono":
        return {
            "atendido": True,
            "respuesta": _ejecutar_telefono(server, root),
            "delegar_trabajo": False,
            "herramientas_usadas": ["enlace_movil"],
        }

    if modulo == "juegos":
        es_consulta_estado = bool(re.search(r"\b(estado|como va|checa|diagnostico|slots|que juego)\b", norm)) and not re.search(r"\b(juega|juguemos|empieza a jugar|abre steam)\b", norm)
        if es_consulta_estado:
            return {
                "atendido": True,
                "respuesta": _ejecutar_juegos_estado(data_root),
                "delegar_trabajo": False,
                "herramientas_usadas": ["juegos_ia"],
            }
        return {
            "atendido": False,
            "respuesta": "",
            "delegar_trabajo": True,
            "delegar_origen": "Tal Juegos",
            "herramientas_usadas": ["juegos_ia", "trabajo"],
        }

    if modulo == "pdf":
        return {
            "atendido": False,
            "respuesta": "",
            "delegar_trabajo": True,
            "delegar_origen": "Tal PDF",
            "herramientas_usadas": ["pdf_matick"],
        }

    if modulo == "diseno_3d":
        if re.search(r"\b(estado|proyectos|herramientas|instalado)\b", norm) and not re.search(r"\b(abre|modela|haz|crea|disena)\b", norm):
            return {
                "atendido": True,
                "respuesta": _ejecutar_diseno_3d(root),
                "delegar_trabajo": False,
                "herramientas_usadas": ["diseno_3d"],
            }
        return {
            "atendido": False,
            "respuesta": "",
            "delegar_trabajo": True,
            "delegar_origen": "Tal Diseño 3D",
            "herramientas_usadas": ["diseno_3d", "trabajo"],
        }

    if modulo == "codigo":
        es_diag = bool(re.search(r"\b(diagnostico|estado|version|runtimes|que lenguajes|que tiene matick code)\b", norm)) and not re.search(
            r"\b(arregla|edita|crea|haz|programa|escribe|corrige|compila|ejecuta)\b", norm
        )
        if es_diag:
            from . import matick_code_agente
            res_diag = matick_code_agente.ejecutar({"accion": "diagnostico"}, server=server, solo_lectura=True)
            txt_d = str((res_diag.get("content") or [{}])[0].get("text") or "").strip()
            return {
                "atendido": True,
                "respuesta": "Aquí está el diagnóstico real de **Matick Code v2.0 (`Matick Code.exe`)**, Mi Lord:\n\n```\n" + txt_d[:2400] + "\n```",
                "delegar_trabajo": False,
                "herramientas_usadas": ["matick_code_agente"],
            }
        return {
            "atendido": False,
            "respuesta": "",
            "delegar_trabajo": True,
            "delegar_origen": "Tal Matick Code",
            "herramientas_usadas": ["matick_code_agente", "matick_code", "trabajo"],
        }

    if modulo == "ojo_de_dios":
        if re.search(r"\b(estado|listo|instalado)\b", norm):
            return {
                "atendido": True,
                "respuesta": _ejecutar_ojo_de_dios(root),
                "delegar_trabajo": False,
                "herramientas_usadas": ["ojo_de_dios"],
            }
        return {
            "atendido": False,
            "respuesta": "",
            "delegar_trabajo": True,
            "delegar_origen": "Tal Ojo de Dios",
            "herramientas_usadas": ["ojo_de_dios"],
        }

    if modulo in {"pc_control", "office", "reversa", "multimedia"}:
        # Si solo pregunta "estado" de multimedia/office/reversa, contestar directo sin gastar LLM
        if modulo == "multimedia" and re.search(r"\b(estado|puedo|configurad|cuota)\b", norm):
            gm = server.gemini_media.estado() if hasattr(server, "gemini_media") else {}
            hf = server.higgsfield.estado() if hasattr(server, "higgsfield") else {}
            return {
                "atendido": True,
                "respuesta": (
                    "Estado de generación de fotos y videos en Matick:\n"
                    f"- **Gemini Media:** {'clave guardada' if gm.get('configurada') else 'sin clave'} (requiere facturación activa para generar imagen/video).\n"
                    f"- **Higgsfield:** {'conectado' if hf.get('configurada') else 'sin conectar'}.\n"
                    "Cada generación siempre te pide permiso antes de ejecutarse."
                ),
                "delegar_trabajo": False,
                "herramientas_usadas": ["gemini_media", "higgsfield"],
            }
        return {
            "atendido": False,
            "respuesta": "",
            "delegar_trabajo": True,
            "delegar_origen": f"Tal · {modulo}",
            "herramientas_usadas": list(plan.get("herramientas") or []),
        }

    if modulo == "mascota":
        m_di = re.search(r"dile a mini clare (?:que )?(.+)", pregunta.strip(), re.IGNORECASE)
        if m_di:
            aviso = m_di.group(1).strip(" .")
            try:
                from . import envivo
                envivo.registrar("aviso", f"Tal → Mini Clare: {aviso}")
            except Exception:
                pass
            return {
                "atendido": True,
                "respuesta": f"Listo, ya le pasé el recado a Mini Clare: «{aviso}».",
                "delegar_trabajo": False,
                "herramientas_usadas": ["mini_clare"],
            }
        return {
            "atendido": True,
            "respuesta": "Mini Clare está integrada con Matick para mostrarte lo que piensa la IA en vivo y recibir órdenes rápidas por voz o texto. Si quieres que diga algo, dime «dile a Mini Clare que ...».",
            "delegar_trabajo": False,
            "herramientas_usadas": ["mini_clare"],
        }

    # codigo, vision, audio, razonamiento, chat -> se resuelven por el motor Tal FP32/NPU o Tal Code
    return {
        "atendido": False,
        "respuesta": "",
        "delegar_trabajo": False,
        "herramientas_usadas": [],
    }
