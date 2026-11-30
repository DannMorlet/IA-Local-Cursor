"""Orquestador IA de Matick Studio LM (espacio experimental separado de Trabajo).

Flujo dedicado de 5 etapas donde el Modelo de Decisión manda primero y trabaja en pareja
estrecha con el Agente Enrutador para elegir/cargar/descargar el modelo de IA más apto:
  1. Cargar primero el Modelo de Decisión (NPU Intel AI Boost o GPU RTX 5060).
  2. El Modelo de Decisión decide si se usará Embedding/RAG o NO (para máxima velocidad).
  3. El Agente Enrutador + Modelo de Decisión eligen el especialista y el modelo GGUF
     más apto para ESTA petición: lo conserva si ya coincide o descarga el anterior y carga
     el modelo óptimo.
  4. El mismo Modelo de Decisión planifica toda la tarea (estrategia, alcance, fases y
     si necesita fijar un objetivo inicial concreto).
  5. El modelo de IA cargado procesa toda la información y trabaja completamente con el
     proyecto usando las capacidades de Trabajo; si necesita decidir cómo comenzar primero
     o re-priorizar, vuelve a recurrir al Modelo de Decisión (`definir_objetivo_orquestador`)
     para definir el objetivo y continuar hasta terminar y verificar.

No modifica el flujo ni las preferencias de Trabajo ni de Chat normal.
"""
from __future__ import annotations

import re
import threading
import time
import unicodedata
from typing import Any, Callable

from . import agentes as agentes_mod
from . import decisiones as decisiones_mod
from . import envivo
from . import gpu_ram_tuner
from . import modelo_decision

# ----------------------------------------------------------------- Estado por hilo del turno
_TURNO_LOCAL = threading.local()


def turno_activo() -> bool:
    """True solo mientras este hilo ejecuta un turno de Orquestador IA."""
    return bool(getattr(_TURNO_LOCAL, "activo", False))


def _reconsultas_lista() -> list[dict[str, Any]]:
    lst = getattr(_TURNO_LOCAL, "reconsultas", None)
    if lst is None:
        lst = []
        _TURNO_LOCAL.reconsultas = lst
    return lst


def _norm(texto: str) -> str:
    t = unicodedata.normalize("NFKD", str(texto or "").casefold())
    return "".join(c for c in t if not unicodedata.combining(c))


# ----------------------------------------------------------------- Catálogo de decisiones tipadas
_EMBEDDING_CRITERIOS = {
    "si_embedding": (
        "Needs searching the user's private local knowledge base (RAG), past project memories, "
        "previous chats, personal photos/videos index, Matick features/documentation, health/watch notes "
        "or saved lessons from earlier sessions."
    ),
    "no_embedding": (
        "Self-contained task, direct coding/file editing where local tools inspect current workspace files, "
        "direct shell/PC action, web search, math, creative draft or quick question that does NOT require "
        "loading or querying local embedding vectors."
    ),
}

_PERFIL_MODELO_CRITERIOS = {
    "rapido_ligero": (
        "Simple greeting, brief question, quick rename/open/status check, or trivial single-step action "
        "best handled by a fast lightweight local model."
    ),
    "equilibrado_herramientas": (
        "Practical PC work, managing files, documents (PDF/Word/Excel), web research, music, camera, "
        "or general multi-tool assistant tasks best handled by a balanced tool-calling model."
    ),
    "potente_codigo_razonamiento": (
        "Complex software engineering, multi-file debugging, deep architecture planning, reverse engineering, "
        "hard math/logic reasoning, or full project implementation needing the strongest coding/reasoning model."
    ),
    "vision_multimodal": (
        "Requires looking at attached images, screenshots, camera frames, UI inspection, or visual analysis "
        "using a vision-capable multimodal model."
    ),
}

_ALCANCE_CRITERIOS = {
    "directa": "Can be completed cleanly in one quick step or a single tool call.",
    "pasos_multiples": "Requires inspecting, executing 2 to 4 coordinated actions, and verifying results.",
    "proyecto_completo": "Broad engineering, creation, or multi-part project requiring clear first objective, structured phases, execution, and end-to-end verification.",
}

_ARRANQUE_CRITERIOS = {
    "inspeccionar_primero": "Read and inspect existing files, folders, git state, or real environment before editing anything.",
    "definir_arquitectura": "Clarify scope, design the structure/components, and define the exact first milestone before building.",
    "ejecutar_directo": "Run the direct requested tool/action right away and verify its real output.",
    "investigar_fuentes": "Search web/docs/skills or collect factual context first, then synthesize or act.",
    "diagnosticar_y_probar": "Reproduce the bug, read full logs/errors, isolate root cause, patch cleanly, and re-test.",
}

_CLARIDAD_CRITERIOS = {
    "objetivo_claro": "The user gave a single concrete, unambiguous first step.",
    "definir_objetivo_primero": "The request has multiple parts, open project scope, or competing priorities and benefits from locking the exact #1 starting objective first.",
}

_OBJETIVOS_INICIO_DEFECTO = {
    "inspeccionar_estado_real": "Inspect the project workspace, real files, logs, and current state first to avoid guessing.",
    "diagnosticar_causa_raiz": "Reproduce and diagnose the exact root cause of the issue before changing any code.",
    "disenar_plan_y_estructura": "Define the architecture, file layout, and step-by-step deliverables before implementation.",
    "implementar_nucleo_funcional": "Build or apply the main requested change cleanly with local tools right away.",
    "investigar_referencias": "Research external docs, web sources, or existing skills before deciding implementation.",
    "verificar_y_corregir_pruebas": "Run syntax checks, tests, or live verification to validate behavior and fix regressions.",
}

_OBJETIVO_INICIO_ES = {
    "inspeccionar_estado_real": "Inspeccionar primero el estado real del proyecto, archivos y entorno antes de modificar nada.",
    "diagnosticar_causa_raiz": "Reproducir el fallo y aislar la causa raíz exacta antes de aplicar parches.",
    "disenar_plan_y_estructura": "Definir la arquitectura, los archivos involucrados y el orden de entregables antes de construir.",
    "implementar_nucleo_funcional": "Implementar directamente el núcleo del cambio pedido con herramientas locales.",
    "investigar_referencias": "Consultar documentación, fuentes web o habilidades guardadas antes de ejecutar.",
    "verificar_y_corregir_pruebas": "Ejecutar pruebas, sintaxis y validación real para comprobar y corregir errores.",
}

_PERFIL_ES = {
    "rapido_ligero": "Rápido / ligero",
    "equilibrado_herramientas": "Equilibrado (herramientas)",
    "potente_codigo_razonamiento": "Potente (código y razonamiento)",
    "vision_multimodal": "Multimodal (visión)",
}

_ALCANCE_ES = {
    "directa": "Acción directa",
    "pasos_multiples": "Varios pasos",
    "proyecto_completo": "Proyecto completo",
}

_ARRANQUE_ES = {
    "inspeccionar_primero": "Inspeccionar estado real primero",
    "definir_arquitectura": "Definir arquitectura y objetivo inicial",
    "ejecutar_directo": "Ejecutar herramienta directa y comprobar",
    "investigar_fuentes": "Investigar fuentes/habilidades primero",
    "diagnosticar_y_probar": "Diagnosticar causa raíz y probar",
}

_SENAL_EMBEDDING_SI = re.compile(
    r"\b(rag|memoria|recuerd\w*|acuerdas|ayer|antes|hablamos|conversacion(?:es)?\s+anterior|mis\s+fotos|"
    r"mis\s+videos|galeria|indice\s+visual|que\s+sabe\s+matick|capacidades\s+de\s+matick|bitacora|"
    r"mis\s+documentos|mi\s+salud|mi\s+reloj|morlet\s+reloj|mis\s+proyectos\s+guardados)\b",
    re.I,
)
_SENAL_SALUDO_CORTO = re.compile(
    r"^(?:hola+|buenos?\s+d[ií]as|buenas?\s+tardes|buenas?\s+noches|hey+|qu[eé]\s+(?:tal|onda)|"
    r"c[oó]mo\s+est[aá]s|gracias|muchas\s+gracias|ok+|listo|perfecto)[\s.!¡¿?]*$",
    re.I,
)
_SENAL_VISION = re.compile(
    r"\b(imagen|foto|captura|screenshot|pantalla|camara|webcam|mira\s+mi|que\s+ves|visual|diagrama)\b",
    re.I,
)


# ----------------------------------------------------------------- Herramienta de re-consulta del LLM al Modelo de Decisión
DEFINIR_OBJETIVO_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "definir_objetivo_orquestador",
        "description": (
            "Vuelve a consultar al Modelo de Decisión local (NPU/GPU, ~50 ms) cuando necesites decidir cómo "
            "comenzar primero, qué objetivo priorizar o qué enfoque conviene más para seguir trabajando "
            "completamente con el proyecto. Devuelve el objetivo ganador con probabilidades y guía de ejecución."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "situacion": {
                    "type": "string",
                    "description": "Resumen corto del proyecto, archivos vistos o estado actual de la tarea.",
                },
                "duda": {
                    "type": "string",
                    "description": "Qué necesitas decidir para comenzar primero o elegir el siguiente objetivo.",
                },
                "opciones": {
                    "type": "object",
                    "description": (
                        "Opcional: 2 a 6 objetivos/enfoques candidatos como {clave_corta: descripcion}. "
                        "Si se omite, el Modelo de Decisión evalúa las rutas estándar de inicio de proyecto."
                    ),
                    "additionalProperties": {"type": "string"},
                },
            },
            "required": ["situacion", "duda"],
        },
    },
}


# ----------------------------------------------------------------- Etapa 1: Cargar primero el Modelo de Decisión
def asegurar_modelo_decision(espera_s: float = 12.0) -> dict[str, Any]:
    """Asegura que el Modelo de Decisión cargue PRIMERO antes de embeddings o LLM."""
    t0 = time.perf_counter()
    motor = modelo_decision.MOTOR
    est = dict(motor.estado)
    instalado = modelo_decision.instalado()

    if not instalado:
        return {
            "ok": False,
            "cargado": False,
            "ya_cargado": False,
            "modelo": "Respaldo local (sin modelo de decisión instalado)",
            "dispositivo": "cpu",
            "ms": round((time.perf_counter() - t0) * 1000, 1),
            "error": "No hay modelos en modelos/decision ni npu/modelos.",
        }

    if est.get("cargado"):
        return {
            "ok": True,
            "cargado": True,
            "ya_cargado": True,
            "modelo": est.get("modelo_nombre") or est.get("modelo_id") or modelo_decision.NOMBRE,
            "dispositivo": est.get("dispositivo") or est.get("backend") or "auto",
            "ms": round((time.perf_counter() - t0) * 1000, 1),
            "error": "",
        }

    envivo.registrar("modelo", "🎯 Orquestador IA · Etapa 1: cargando primero el Modelo de Decisión…")
    motor.iniciar()
    limite = time.monotonic() + max(1.0, float(espera_s))
    while time.monotonic() < limite:
        est = dict(motor.estado)
        if est.get("cargado"):
            break
        if not est.get("cargando") and est.get("error"):
            break
        time.sleep(0.08)

    est = dict(motor.estado)
    ms = round((time.perf_counter() - t0) * 1000, 1)
    cargado = bool(est.get("cargado"))
    nombre = est.get("modelo_nombre") or est.get("modelo_id") or modelo_decision.NOMBRE
    disp = est.get("dispositivo") or est.get("backend") or "auto"
    if cargado:
        envivo.registrar("aviso", "🎯 Modelo de Decisión cargado primero (%s · %s · %.0f ms)." % (nombre, disp, ms))
    else:
        envivo.registrar("aviso", "🎯 Modelo de Decisión no alcanzó a quedar listo (%s); usaré respaldo local." % (
            est.get("error") or "cargando"))
    return {
        "ok": cargado,
        "cargado": cargado,
        "ya_cargado": False,
        "modelo": nombre,
        "dispositivo": disp,
        "ms": ms,
        "error": str(est.get("error") or ""),
    }


def _decidir_lote(server: Any, estado: dict[str, Any], preguntas: dict[str, dict[str, Any]],
                  workflow: str, espera: float = 4.0) -> tuple[dict[str, Any], float, str]:
    """Ejecuta un lote de preguntas tipadas en el Modelo de Decisión con respaldo seguro."""
    t0 = time.perf_counter()
    res = None
    if modelo_decision.MOTOR.estado.get("cargado"):
        res = modelo_decision.MOTOR.decidir(estado, preguntas, workflow=workflow, espera=espera)
    if res and isinstance(res.get("answers"), dict):
        motor_nom = (modelo_decision.MOTOR.estado.get("modelo_nombre")
                     or modelo_decision.MOTOR.estado.get("modelo_id")
                     or modelo_decision.NOMBRE)
        return res["answers"], round(float(res.get("ms") or ((time.perf_counter() - t0) * 1000)), 1), motor_nom

    # Respaldo local (decisiones.evaluar) si el worker no está disponible
    if server is not None:
        try:
            entrada = "\n".join(f"{k}: {v}" for k, v in estado.items() if str(v).strip())
            ev = decisiones_mod.evaluar(server, {"input": entrada[:4000], "questions": preguntas})
            out: dict[str, Any] = {}
            for qid, d in (ev.get("decisions") or {}).items():
                out[qid] = {
                    "label": d.get("top_choice") or d.get("label") or "",
                    "confidence": float(d.get("confidence") or d.get("probability") or 0.5),
                    "probabilities": d.get("probabilities") or {},
                }
            return out, round(float(ev.get("ms") or ((time.perf_counter() - t0) * 1000)), 1), str(ev.get("model") or "decisiones-local")
        except Exception:  # noqa: BLE001
            pass

    # Respaldo heurístico mínimo (solo si ningún motor respondió)
    out_fb: dict[str, Any] = {}
    for qid, spec in preguntas.items():
        crit = list((spec.get("criteria") or {}).keys())
        primero = crit[0] if crit else ""
        out_fb[qid] = {"label": primero, "confidence": 0.5, "probabilities": {primero: 0.5} if primero else {}}
    return out_fb, round((time.perf_counter() - t0) * 1000, 1), "reglas-respaldo"


# ----------------------------------------------------------------- Etapa 2 y 4: Decidir Embedding + Planificar toda la tarea
def analizar_y_planificar(
    server: Any,
    texto: str,
    contexto: str = "",
    *,
    tiene_imagenes: bool = False,
    tiene_adjuntos: bool = False,
) -> dict[str, Any]:
    """En una pasada rápida del Modelo de Decisión:
    1) Decide si usar Embedding/RAG o saltarlo para ir más rápido.
    2) Elige especialista del Agente Enrutador y perfil de modelo IA óptimo.
    3) Planifica toda la tarea (estrategia, alcance, arranque, pasos y objetivo inicial).
    """
    texto_limpio = str(texto or "").strip()
    t_norm = _norm(texto_limpio)
    estado = {"user request": texto_limpio[:1500]}
    if contexto.strip():
        estado["recent conversation"] = contexto[-700:]
    if tiene_imagenes:
        estado["attachments"] = "User attached images or visual media."
    elif tiene_adjuntos:
        estado["attachments"] = "User attached local files to inspect."

    preguntas = {
        "embedding": {
            "type": "choice",
            "instructions": "Does this request require loading and querying local embedding vectors / RAG memory, or should embeddings be skipped for maximum speed?",
            "criteria": _EMBEDDING_CRITERIOS,
        },
        "agente": {
            "type": "choice",
            "instructions": "Which specialist agent should handle this user request?",
            "criteria": modelo_decision.AGENTES,
        },
        "perfil_modelo": {
            "type": "choice",
            "instructions": "Which local AI model tier fits this task best?",
            "criteria": _PERFIL_MODELO_CRITERIOS,
        },
        "estrategia": {
            "type": "choice",
            "instructions": "Which execution strategy should the orchestrator follow to plan and solve this task cleanly?",
            "criteria": modelo_decision.ESTRATEGIAS,
        },
        "alcance": {
            "type": "choice",
            "instructions": "How broad is the scope of this request?",
            "criteria": _ALCANCE_CRITERIOS,
        },
        "arranque": {
            "type": "choice",
            "instructions": "What should be the exact first phase when starting this task?",
            "criteria": _ARRANQUE_CRITERIOS,
        },
        "claridad_inicio": {
            "type": "choice",
            "instructions": "Is the starting objective completely unambiguous, or should the Decision Model lock down the first objective before coding/acting?",
            "criteria": _CLARIDAD_CRITERIOS,
        },
    }

    answers, ms_lote, motor_nom = _decidir_lote(server, estado, preguntas, workflow="orquestador_plan")

    def _pick(qid: str, default: str) -> tuple[str, float, dict[str, float]]:
        a = answers.get(qid) or {}
        lbl = str(a.get("label") or default)
        conf = round(float(a.get("confidence") or 0.5), 4)
        probs = {str(k): round(float(v), 4) for k, v in sorted(
            (a.get("probabilities") or {}).items(), key=lambda kv: -float(kv[1]))}
        return lbl, conf, probs

    emb_lbl, emb_conf, emb_probs = _pick("embedding", "no_embedding")
    ag_lbl, ag_conf, ag_probs = _pick("agente", "trabajo")
    perf_lbl, perf_conf, perf_probs = _pick("perfil_modelo", "equilibrado_herramientas")
    est_lbl, est_conf, est_probs = _pick("estrategia", "accion_directa_pc")
    alc_lbl, alc_conf, _ = _pick("alcance", "pasos_multiples")
    arr_lbl, arr_conf, _ = _pick("arranque", "inspeccionar_primero")
    cla_lbl, cla_conf, _ = _pick("claridad_inicio", "objetivo_claro")

    # Calibración inteligente de Embedding (priorizando velocidad real cuando no hace falta)
    es_saludo = bool(_SENAL_SALUDO_CORTO.match(texto_limpio))
    pide_memoria_explicita = bool(_SENAL_EMBEDDING_SI.search(t_norm))
    if es_saludo and not tiene_adjuntos:
        usar_embedding = False
        motivo_emb = "Saludo o mensaje breve: Embedding saltado para respuesta instantánea."
    elif pide_memoria_explicita:
        usar_embedding = True
        motivo_emb = "El pedido menciona memoria/RAG/archivos previos: Embedding activado."
    elif ag_lbl == "multimedia":
        usar_embedding = True
        motivo_emb = "Especialista multimedia detectado: Embedding Gemma 2 activado."
    else:
        p_si = float(emb_probs.get("si_embedding", emb_conf if emb_lbl == "si_embedding" else 1.0 - emb_conf))
        usar_embedding = emb_lbl == "si_embedding" and p_si >= 0.54
        motivo_emb = (
            "Modelo de Decisión activó Embedding/RAG (%d %% de relevancia)." % round(p_si * 100)
            if usar_embedding else
            "Modelo de Decisión saltó Embedding/RAG (%d %% directo) para mayor velocidad." % round((1.0 - p_si) * 100)
        )

    # Si hay imágenes o pide visión explícita, asegurar perfil multimodal
    requiere_vision = bool(tiene_imagenes or _SENAL_VISION.search(t_norm) or perf_lbl == "vision_multimodal")
    if requiere_vision:
        perf_lbl = "vision_multimodal"

    decision_agente = {
        "tipo": ag_lbl,
        "confianza": ag_conf,
        "probabilidades": ag_probs,
        "ms": ms_lote,
        "motor": motor_nom,
    }

    # Re-consulta automática inicial si el alcance es proyecto completo o inicio ambiguo
    objetivo_inicial = None
    if not es_saludo and (cla_lbl == "definir_objetivo_primero" or alc_lbl == "proyecto_completo"):
        objetivo_inicial = definir_objetivo_con_decision(
            server,
            situacion=texto_limpio[:1200],
            duda="Define the exact #1 starting objective to begin working cleanly on this project.",
            opciones=None,
            origen="pre_arranque",
        )

    pasos = _construir_plan_pasos(
        texto_limpio, ag_lbl, est_lbl, alc_lbl, arr_lbl, usar_embedding, objetivo_inicial
    )

    return {
        "motor": motor_nom,
        "ms": ms_lote,
        "usar_embedding": usar_embedding,
        "embedding_confianza": emb_conf,
        "embedding_probs": emb_probs,
        "embedding_motivo": motivo_emb,
        "decision_agente": decision_agente,
        "perfil_modelo": perf_lbl,
        "perfil_nombre": _PERFIL_ES.get(perf_lbl, perf_lbl),
        "perfil_confianza": perf_conf,
        "perfil_probs": perf_probs,
        "requiere_vision": requiere_vision,
        "estrategia": est_lbl,
        "estrategia_confianza": est_conf,
        "estrategia_guia": getattr(modelo_decision, "ESTRATEGIAS_GUIA", {}).get(est_lbl, ""),
        "alcance": alc_lbl,
        "alcance_nombre": _ALCANCE_ES.get(alc_lbl, alc_lbl),
        "arranque": arr_lbl,
        "arranque_nombre": _ARRANQUE_ES.get(arr_lbl, arr_lbl),
        "arranque_confianza": arr_conf,
        "requiere_objetivo_previo": cla_lbl == "definir_objetivo_primero",
        "claridad_confianza": cla_conf,
        "objetivo_inicial": objetivo_inicial,
        "pasos": pasos,
    }


def _construir_plan_pasos(
    texto: str,
    tipo_agente: str,
    estrategia: str,
    alcance: str,
    arranque: str,
    usar_embedding: bool,
    objetivo_inicial: dict[str, Any] | None,
) -> list[dict[str, str]]:
    pasos: list[dict[str, str]] = []
    if usar_embedding:
        pasos.append({"texto": "Consultar memoria/RAG con Embedding Gemma 2 en el dominio relevante.", "estado": "en_curso"})
    else:
        pasos.append({"texto": "Saltar Embeddings/RAG (vía rápida decidida por el Modelo de Decisión).", "estado": "hecho"})

    if objetivo_inicial and objetivo_inicial.get("objetivo_es"):
        pasos.append({"texto": "Objetivo inicial definido: " + objetivo_inicial["objetivo_es"], "estado": "en_curso"})
    else:
        pasos.append({"texto": _ARRANQUE_ES.get(arranque, "Inspeccionar contexto real primero") + ".", "estado": "en_curso"})

    if tipo_agente == "codigo" or estrategia == "programar_y_probar":
        pasos.append({"texto": "Leer archivos reales del proyecto, implementar el cambio preciso y probar en entorno real.", "estado": "pendiente"})
        pasos.append({"texto": "Verificar sintaxis/pruebas y reportar evidencia exacta de lo cambiado.", "estado": "pendiente"})
    elif tipo_agente == "web" or estrategia == "investigar_y_aprender":
        pasos.append({"texto": "Consultar y contrastar fuentes reales en la web o documentación local.", "estado": "pendiente"})
        pasos.append({"texto": "Entregar síntesis verificada con fuentes y siguiente paso concreto.", "estado": "pendiente"})
    elif tipo_agente == "conversacion" and alcance == "directa":
        pasos.append({"texto": "Responder de forma directa, clara y en español de México.", "estado": "pendiente"})
    else:
        pasos.append({"texto": "Ejecutar las herramientas locales necesarias y continuar el proyecto hasta completarlo.", "estado": "pendiente"})
        pasos.append({"texto": "Comprobar el resultado real antes de entregar el resumen final.", "estado": "pendiente"})
    return pasos


# ----------------------------------------------------------------- Re-consulta al Modelo de Decisión para definir objetivo
def definir_objetivo_con_decision(
    server: Any,
    situacion: str,
    duda: str,
    opciones: dict[str, str] | None = None,
    *,
    origen: str = "herramienta_llm",
) -> dict[str, Any]:
    """Vuelve a consultar al Modelo de Decisión para fijar el objetivo exacto de arranque o prioridad."""
    criterios: dict[str, str] = {}
    es_personalizado = False
    if isinstance(opciones, dict):
        for k, v in list(opciones.items())[:8]:
            ks = str(k).strip()[:60]
            vs = str(v).strip()[:300]
            if ks and vs:
                criterios[ks] = vs
        if len(criterios) >= 2:
            es_personalizado = True
    if not es_personalizado:
        criterios = dict(_OBJETIVOS_INICIO_DEFECTO)

    estado = {
        "project situation": str(situacion or "")[:1800],
        "decision needed": str(duda or "Define the #1 starting objective to work on the project.")[:600],
    }
    preguntas = {
        "objetivo_ganador": {
            "type": "choice",
            "instructions": (
                "The AI model needs to decide how to start or what objective to prioritize first to complete "
                "the project successfully. Choose the single best concrete objective."
            ),
            "criteria": criterios,
        }
    }
    answers, ms, motor_nom = _decidir_lote(server, estado, preguntas, workflow="orquestador_objetivo", espera=6.0)
    a = answers.get("objetivo_ganador") or {}
    clave = str(a.get("label") or next(iter(criterios)))
    conf = round(float(a.get("confidence") or 0.5), 4)
    probs = {str(k): round(float(v), 4) for k, v in sorted(
        (a.get("probabilities") or {}).items(), key=lambda kv: -float(kv[1]))}
    objetivo_es = criterios.get(clave, clave) if es_personalizado else _OBJETIVO_INICIO_ES.get(clave, criterios.get(clave, clave))

    registro = {
        "origen": origen,
        "duda": str(duda or "")[:240],
        "clave": clave,
        "objetivo_es": objetivo_es,
        "confianza": conf,
        "probabilidades": probs,
        "ms": ms,
        "motor": motor_nom,
    }
    _reconsultas_lista().append(registro)
    envivo.registrar(
        "herramienta",
        "🎯 Re-consulta al Modelo de Decisión (%s, %.0f ms) → Objetivo: %s (%d %%)"
        % (origen, ms, objetivo_es[:110], round(conf * 100)),
    )
    return registro


def llamar_definir_objetivo_tool(server: Any, args: dict[str, Any]) -> dict[str, Any]:
    """Ejecutor MCP/tool de `definir_objetivo_orquestador` cuando el LLM vuelve a consultar al Modelo de Decisión."""
    situacion = str(args.get("situacion") or "").strip()
    duda = str(args.get("duda") or "").strip()
    opciones = args.get("opciones") if isinstance(args.get("opciones"), dict) else None
    if not situacion and not duda:
        return {
            "content": [{"type": "text", "text": "Faltan 'situacion' y 'duda' para consultar al Modelo de Decisión."}],
            "isError": True,
        }
    r = definir_objetivo_con_decision(server, situacion, duda, opciones, origen="llm_en_turno")
    top_probs = ", ".join("%s: %d %%" % (k, round(v * 100)) for k, v in list(r["probabilidades"].items())[:4])
    texto = (
        f"Objetivo definido por el Modelo de Decisión ({r['motor']}, {r['ms']:.0f} ms):\n"
        f"- Clave elegida: {r['clave']} (seguridad {round(r['confianza'] * 100)} %)\n"
        f"- Objetivo prioritario: {r['objetivo_es']}\n"
        f"- Distribución: {top_probs}\n"
        "Ahora sigue trabajando completamente con el proyecto ejecutando este objetivo con tus herramientas hasta verificar el resultado."
    )
    return {"content": [{"type": "text", "text": texto}], "isError": False}


# ----------------------------------------------------------------- Etapa 3: Agente Enrutador + Carga/Descarga dinámica del modelo IA más apto
def _es_modelo_grande_moe(modelo: dict[str, Any]) -> bool:
    gb = agentes_mod._gb(modelo)
    return gb > 9.0 or agentes_mod._es_moe(modelo)


def _puntaje_orquestador(
    modelo: dict[str, Any],
    tipo: str,
    perfil: str,
    vision: bool,
    alcance: str,
    permitir_moe: bool,
) -> float:
    gb = agentes_mod._gb(modelo)
    if gb < 0.8:
        return -100.0
    if vision and not modelo.get("vision"):
        return -100.0

    es_grande = _es_modelo_grande_moe(modelo)
    if es_grande and not permitir_moe:
        return -80.0

    hw = agentes_mod.hardware()
    en_gpu = gb <= max(6.5, hw["vram_gb"] - 1.1)
    nombre = _norm(modelo.get("name") or modelo.get("relative_path") or "")

    # Base afinada por perfil elegido por el Modelo de Decisión
    if perfil == "vision_multimodal":
        p = 32.0 + min(gb, 6.5) * 2.5 - (0.0 if en_gpu else 18.0)
        if modelo.get("preferred"):
            p += 5.0
        if "gemma-4" in nombre:
            p += 6.0
        return p

    if perfil == "rapido_ligero" or (tipo == "conversacion" and alcance == "directa"):
        p = 44.0 - gb * 3.2 + (10.0 if modelo.get("preferred") else 0.0) + (6.0 if "mexicano" in nombre else 0.0)
        if not en_gpu:
            p -= 35.0
        if re.search(r"e2b|4b|3b", nombre):
            p += 5.0
        return p

    if perfil == "potente_codigo_razonamiento" or tipo in ("codigo", "razonamiento"):
        p = 20.0 + min(gb, 8.0) * 3.2
        if re.search(r"qwen3\.5-9b|qwen3\.6|deepseek-r1|muse-glimmer|12b", nombre):
            p += 11.0
        if tipo == "codigo" and re.search(r"qwen3\.5-9b|qwen3\.6|muse-glimmer|coder", nombre):
            p += 7.0
        if tipo == "razonamiento" and re.search(r"deepseek-r1|qwen3\.5-9b|qwen3\.6", nombre):
            p += 6.0
        if permitir_moe and alcance == "proyecto_completo" and es_grande:
            p += 10.0
        elif not en_gpu:
            p -= 14.0
        return p

    # perfil == "equilibrado_herramientas" (trabajo / web / multimedia / general)
    p = 24.0 + min(gb, 6.5) * 3.0 - (0.0 if en_gpu else 24.0)
    if re.search(r"qwen3\.5-9b|gemma-4-e4b|gemma-4-12b|qwen3\.5-4b", nombre):
        p += 7.0
    if modelo.get("vision"):
        p += 3.0
    if tipo == "multimedia":
        p += 8.0 - gb
    return p


def elegir_modelo_para_orquestador(
    inventario: list[dict[str, Any]],
    tipo: str,
    perfil: str,
    *,
    vision: bool = False,
    alcance: str = "pasos_multiples",
    cargado: str | None = None,
    permitir_moe: bool = False,
) -> dict[str, Any]:
    """Elige el modelo GGUF más apto para ESTA tarea (permite cambiar de modelo cuando otro es claramente mejor)."""
    candidatos = [
        m for m in inventario
        if m.get("chat_supported") is not False
        and m.get("type") != "embedding"
        and m.get("key")
        and agentes_mod._cabe(m)
    ]
    if not candidatos:
        return {"modelo": None, "nombre": "", "cambiar": False, "motivo": "No hay modelos GGUF locales compatibles.", "ranking": []}

    puntuados = [
        (_puntaje_orquestador(m, tipo, perfil, vision, alcance, permitir_moe), m)
        for m in candidatos
    ]
    puntuados.sort(key=lambda it: it[0], reverse=True)
    # Si todos quedaron con puntaje negativo (p. ej. sin visión o sin no-MoE), relajar filtro suavemente
    if puntuados[0][0] <= -50.0 and not permitir_moe:
        puntuados = [
            (_puntaje_orquestador(m, tipo, perfil, vision, alcance, True), m)
            for m in candidatos
        ]
        puntuados.sort(key=lambda it: it[0], reverse=True)

    mejor_sc, mejor = puntuados[0]
    ranking = [
        {"key": m["key"], "nombre": m.get("name") or m["key"], "gb": round(agentes_mod._gb(m), 1),
         "vision": bool(m.get("vision")), "puntaje": round(sc, 1)}
        for sc, m in puntuados[:5]
    ]

    if cargado and cargado == mejor["key"]:
        return {
            "modelo": mejor["key"],
            "nombre": mejor.get("name") or mejor["key"],
            "cambiar": False,
            "motivo": "Ya está cargado el modelo más apto para %s (%s)." % (_PERFIL_ES.get(perfil, perfil), mejor.get("name")),
            "ranking": ranking,
        }

    if cargado:
        actual = next((m for m in candidatos if m["key"] == cargado), None)
        if actual is not None:
            actual_sc = _puntaje_orquestador(actual, tipo, perfil, vision, alcance, permitir_moe)
            # Tolerancia estrecha (3.5 pts): si otro modelo es claramente más apto para esta tarea, SÍ cambia!
            if (mejor_sc - actual_sc) <= 3.5 and not (vision and not actual.get("vision")):
                return {
                    "modelo": actual["key"],
                    "nombre": actual.get("name") or actual["key"],
                    "cambiar": False,
                    "motivo": "El modelo cargado (%s) rinde prácticamente igual que el top para esta tarea (se conserva)." % (
                        actual.get("name") or actual["key"]),
                    "ranking": ranking,
                }

    return {
        "modelo": mejor["key"],
        "nombre": mejor.get("name") or mejor["key"],
        "cambiar": bool(mejor["key"] != cargado),
        "motivo": "%s (%.1f GB%s) elegido por Enrutador + Modelo de Decisión para %s." % (
            mejor.get("name") or mejor["key"],
            agentes_mod._gb(mejor),
            " · visión" if mejor.get("vision") else "",
            _PERFIL_ES.get(perfil, perfil),
        ),
        "ranking": ranking,
    }


def enrutar_y_gestionar_modelo(
    server: Any,
    texto: str,
    contexto: str,
    plan: dict[str, Any],
    *,
    cambio_auto_modelo: bool = True,
    permitir_moe: bool = False,
    modelo_forzado: str | None = None,
    valid_params_fn: Callable[[dict[str, Any], Any], dict[str, Any]],
    load_params_spec: Any,
) -> dict[str, Any]:
    """Acopla el Agente Enrutador con el Modelo de Decisión y carga/descarga el GGUF óptimo."""
    decision_ag = plan["decision_agente"]
    agente = agentes_mod.seleccionar_para_turno(
        server.agentes,
        texto or "",
        "enrutador",
        True,
        contexto=contexto,
        adaptable=True,
        decision=decision_ag,
        modo_decision="priorizar",
        umbral_decision=0.25,
    )
    if not agente:
        agente = server.agentes.obtener(decision_ag.get("tipo") or "trabajo") or server.agentes.obtener("trabajo")

    tipo = (agente or {}).get("tipo") or decision_ag.get("tipo") or "trabajo"
    inventario = server.local.models() if server.use_local else []
    cargado = next((m["key"] for m in inventario if m.get("loaded_instances")), None)

    if modelo_forzado and any(m.get("key") == modelo_forzado for m in inventario):
        sel = {
            "modelo": modelo_forzado,
            "nombre": next((m.get("name") for m in inventario if m.get("key") == modelo_forzado), modelo_forzado),
            "cambiar": modelo_forzado != cargado,
            "motivo": "Modelo elegido manualmente en Orquestador IA.",
            "ranking": [],
        }
    else:
        sel = elegir_modelo_para_orquestador(
            inventario,
            tipo,
            plan["perfil_modelo"],
            vision=bool(plan["requiere_vision"] or (agente or {}).get("vision")),
            alcance=plan["alcance"],
            cargado=cargado,
            permitir_moe=permitir_moe,
        )

    modelo_objetivo = sel.get("modelo") or cargado
    accion_modelo = "conservado"
    descargado = None
    ms_cambio = 0.0
    ajustado = False

    if not cambio_auto_modelo and cargado and not modelo_forzado:
        modelo_objetivo = cargado
        accion_modelo = "conservado"
        sel["motivo"] = "Cambio automático desactivado: se mantuvo el modelo cargado."
    elif modelo_objetivo and modelo_objetivo != cargado and server.use_local:
        t_sw = time.perf_counter()
        if cargado:
            envivo.registrar("modelo", "🔄 Orquestador IA: descargando «%s» para cargar el modelo más apto…" % cargado.split("/")[-1])
            try:
                server.local.unload(cargado)
                descargado = cargado
            except Exception as exc_u:  # noqa: BLE001 - local.load también hace _stop()
                envivo.registrar("aviso", "Orquestador IA: unload previo avisó: %s" % str(exc_u)[:140])

        params_carga = valid_params_fn(server.model_state.get_for_model(modelo_objetivo).get("load") or {}, load_params_spec)
        if agente and agente.get("contexto"):
            params_carga["context_length"] = max(2048, int(agente["contexto"]))
        info_m = next((m for m in inventario if m.get("key") == modelo_objetivo), {})
        tam = int(info_m.get("size_bytes") or 0)
        ruta = server.local._inventory().get(modelo_objetivo)
        gguf_b, mmproj_b = gpu_ram_tuner.tamano_modelo_y_mmproj(ruta, fallback_bytes=tam)
        vram_tot, _ = gpu_ram_tuner.vram_libre_mib()
        params_carga = valid_params_fn(
            gpu_ram_tuner.sanear_parametros_carga(params_carga, gguf_b, mmproj_b, vram_total_mib=vram_tot),
            load_params_spec,
        )
        envivo.registrar("modelo", "⚡ Orquestador IA: cargando «%s» (%s)…" % (
            sel.get("nombre") or modelo_objetivo, sel["motivo"][:100]))
        cargado_r = server.local.load(modelo_objetivo, params_carga)
        efectivos = cargado_r.pop("params_efectivos", params_carga)
        server.model_state.set({"model": modelo_objetivo, "load": efectivos})
        ajustado = bool(cargado_r.get("ajustado"))
        ms_cambio = round((time.perf_counter() - t_sw) * 1000, 1)
        accion_modelo = "cambiado" if descargado else "cargado"
        envivo.registrar(
            "aviso",
            "✅ Orquestador IA: %s → «%s» (%.0f ms)."
            % (("descargó «%s» y cargó" % descargado.split("/")[-1]) if descargado else "cargó",
               sel.get("nombre") or modelo_objetivo, ms_cambio),
        )
    elif modelo_objetivo and modelo_objetivo != server.model_state.get().get("model"):
        server.model_state.set({"model": modelo_objetivo})

    if agente and agente.get("id"):
        try:
            server.agentes.uso(agente["id"])
        except Exception:  # noqa: BLE001
            pass

    nombre_actual = next(
        (m.get("name") for m in inventario if m.get("key") == modelo_objetivo),
        sel.get("nombre") or str(modelo_objetivo or ""),
    )
    nombre_descargado = (
        next((m.get("name") for m in inventario if m.get("key") == descargado), descargado)
        if descargado else None
    )

    return {
        "agente": agente,
        "tipo": tipo,
        "agente_nombre": (agente or {}).get("nombre") or modelo_decision.NOMBRES_ES.get(tipo, tipo),
        "agente_icono": (agente or {}).get("icono") or "🧭",
        "modelo": modelo_objetivo,
        "modelo_nombre": nombre_actual,
        "accion_modelo": accion_modelo,  # conservado | cargado | cambiado
        "descargado": descargado,
        "descargado_nombre": nombre_descargado,
        "ms_cambio": ms_cambio,
        "ajustado": ajustado,
        "motivo_modelo": sel.get("motivo") or "",
        "ranking": sel.get("ranking") or [],
    }


# ----------------------------------------------------------------- Estado público para la barra superior de Orquestador IA
def estado_publico(server: Any) -> dict[str, Any]:
    est_dec = modelo_decision.estado()
    inventario = server.local.models() if getattr(server, "use_local", False) else []
    cargado = next((m for m in inventario if m.get("loaded_instances")), None)
    modelos_chat = [
        {
            "key": m["key"],
            "name": m.get("name") or m["key"],
            "gb": round(agentes_mod._gb(m), 1),
            "vision": bool(m.get("vision")),
            "moe": _es_modelo_grande_moe(m),
            "cargado": bool(m.get("loaded_instances")),
        }
        for m in inventario
        if m.get("chat_supported") is not False and m.get("type") != "embedding" and m.get("key") and agentes_mod._cabe(m)
    ]
    return {
        "decision": {
            "cargado": bool(est_dec.get("cargado")),
            "cargando": bool(est_dec.get("cargando")),
            "instalado": bool(est_dec.get("instalado")),
            "nombre": est_dec.get("nombre") or modelo_decision.NOMBRE,
            "dispositivo": est_dec.get("dispositivo") or est_dec.get("backend") or "auto",
            "ms_promedio": est_dec.get("ms_promedio") or 0,
            "error": est_dec.get("error") or "",
        },
        "embedding_disponible": bool(getattr(server.embeddings, "available", False)),
        "modelo_cargado": (
            {"key": cargado["key"], "name": cargado.get("name") or cargado["key"],
             "gb": round(agentes_mod._gb(cargado), 1), "vision": bool(cargado.get("vision"))}
            if cargado else None
        ),
        "modelos_chat": modelos_chat,
        "hardware": agentes_mod.hardware(),
    }


# ----------------------------------------------------------------- Orquestación completa de un turno
def ejecutar_turno(
    server: Any,
    data: dict[str, Any],
    actor: str,
    *,
    run_work_turn_fn: Callable[..., dict[str, Any]],
    validate_messages_fn: Callable[[Any], str],
    ventana_historial_fn: Callable[[list[dict[str, Any]], int], tuple[list[dict[str, Any]], list[dict[str, Any]]]],
    honestidad_modelo_fn: Callable[[Any], str],
    valid_params_fn: Callable[[dict[str, Any], Any], dict[str, Any]],
    load_params_spec: Any,
    portable_root_fn: Callable[[], Any],
    data_root_fn: Callable[[], Any],
) -> dict[str, Any]:
    """Ejecuta el ciclo completo de Orquestador IA sin tocar el comportamiento de Trabajo ni Chat."""
    from . import adjuntos as adjuntos_mod
    from . import aprendizaje_rag, conversaciones as conversaciones_mod, gemma_funciones, incidencias, matick_code_ajustes as mcaj, rag

    t_total = time.perf_counter()
    messages = data.get("messages")
    last_user_text = validate_messages_fn(messages)
    cambio_auto = data.get("cambio_auto_modelo", True) is not False
    permitir_moe = data.get("permitir_moe") is True
    modelo_forzado = data.get("modelo_forzado") if isinstance(data.get("modelo_forzado"), str) and data.get("modelo_forzado").strip() else None

    if not server.use_local:
        raise ValueError("Orquestador IA necesita el motor local de Matick.")

    server.files.pausar_por(60)
    server.visual.pausar_por(75)

    _TURNO_LOCAL.activo = True
    _TURNO_LOCAL.reconsultas = []

    try:
        # ----------------------------------------------------- ETAPA 1: Cargar PRIMERO Modelo de Decisión
        envivo.registrar("peticion", "🧭 Orquestador IA: " + last_user_text[:400])
        etapa1_dec = asegurar_modelo_decision(espera_s=12.0)

        # Contexto reciente solo de ESTE chat de Orquestador IA
        contexto_reciente = "\n".join(
            str(m.get("content") or "")[:450]
            for m in (messages[:-1][-4:] if isinstance(messages, list) else [])
            if isinstance(m, dict) and str(m.get("content") or "").strip()
        )
        ids_adjuntos = data.get("adjuntos") if isinstance(data.get("adjuntos"), list) else []
        tiene_imagenes = any(
            isinstance(m.get("content"), list)
            and any(isinstance(p, dict) and p.get("type") == "image_url" for p in m["content"])
            for m in messages
        )

        # ----------------------------------------------------- ETAPA 2 & 4: Decidir Embedding + Planificar toda la tarea
        plan = analizar_y_planificar(
            server,
            last_user_text,
            contexto_reciente,
            tiene_imagenes=tiene_imagenes,
            tiene_adjuntos=bool(ids_adjuntos),
        )
        modelo_decision.anunciar(
            plan["decision_agente"],
            True,
            "Orquestador IA · %s · %s" % (plan["perfil_nombre"], plan["embedding_motivo"]),
            modelo_decision.NOMBRES_ES.get(plan["decision_agente"]["tipo"], plan["decision_agente"]["tipo"]),
        )
        envivo.registrar(
            "plan",
            "🗺️ Plan del Modelo de Decisión (%s · %s)" % (plan["alcance_nombre"], plan["arranque_nombre"]),
            {"pasos": plan["pasos"]},
        )

        # ----------------------------------------------------- ETAPA 3: Agente Enrutador + Carga/Descarga del modelo óptimo
        enrutado = enrutar_y_gestionar_modelo(
            server,
            last_user_text,
            contexto_reciente,
            plan,
            cambio_auto_modelo=cambio_auto,
            permitir_moe=permitir_moe,
            modelo_forzado=modelo_forzado,
            valid_params_fn=valid_params_fn,
            load_params_spec=load_params_spec,
        )
        modelo_activo = enrutado.get("modelo")
        if not modelo_activo:
            raise ValueError("No encontré un modelo de IA local compatible para cargar en Orquestador IA.")

        # Aplicar adjuntos una vez conocido el modelo (para saber si admite visión)
        try:
            ctx_cargado = int((getattr(server.local, "_load_params", None) or {}).get("context_length", 16384))
        except (TypeError, ValueError, AttributeError):
            ctx_cargado = 16384
        messages_win, mensajes_ocultos = ventana_historial_fn(messages, max(6000, int(ctx_cargado * 3.3) - 48000))

        adjuntos_info: list[dict[str, Any]] = []
        if ids_adjuntos:
            try:
                inv_act = server.local.models()
                ficha_act = next((m for m in inv_act if m.get("key") == modelo_activo), {})
                adjuntos_info = adjuntos_mod.aplicar(
                    portable_root_fn(),
                    [str(x) for x in ids_adjuntos],
                    messages_win,
                    bool(ficha_act.get("vision")),
                    getattr(server, "visual", None) if plan["usar_embedding"] else None,
                    max_total=max(4000, (ctx_cargado - 12000) * 3),
                )
            except Exception as exc_a:  # noqa: BLE001
                envivo.registrar("error", "Orquestador IA · adjuntos: " + str(exc_a)[:250])

        # ----------------------------------------------------- ETAPA 4b: Embedding/RAG SOLO si el Modelo de Decisión dijo SÍ
        t_emb = time.perf_counter()
        rag_sources: list[dict[str, Any]] = []
        rag_dominio = ""
        rag_context = ""
        if plan["usar_embedding"]:
            server.rags.refresh_if_changed()
            decision_rag = None
            try:
                decision_rag = modelo_decision.seleccionar_rag(last_user_text, contexto_reciente)
            except Exception:  # noqa: BLE001
                decision_rag = None
            if decision_rag:
                rag_dominio = str(decision_rag.get("dominio") or "")
            cols_rag = server.rags.seleccionar_colecciones(last_user_text, decision_rag=decision_rag)
            if enrutado["tipo"] == "codigo":
                for extra_cid in ("ingenieria_codigo", "claude"):
                    if extra_cid not in cols_rag:
                        cols_rag.append(extra_cid)
            rag_sources = server.rags.search(last_user_text, limit=4, collections=cols_rag, decision_rag=decision_rag) if cols_rag else []
            rag_context = server.rags.context_for_matches(rag_sources)
            try:
                notas = aprendizaje_rag.contexto(portable_root_fn(), data.get("proyecto_id"), last_user_text)
                notas += incidencias.contexto(portable_root_fn(), str(portable_root_fn()), last_user_text)
                rec_sem = gemma_funciones.recuerdos_relevantes(server, last_user_text, limite=3)
                rag_context = notas + rec_sem + rag_context
            except Exception:  # noqa: BLE001
                pass
            if enrutado["tipo"] == "multimedia":
                try:
                    ctx_vis = server.visual.contexto(last_user_text)
                    if ctx_vis:
                        rag_context = ctx_vis + "\n\n" + rag_context
                except Exception:  # noqa: BLE001
                    pass
            envivo.registrar("aviso", "🔎 Orquestador IA · Embedding/RAG ejecutado → %d fuente(s)." % len(rag_sources))
        else:
            envivo.registrar("aviso", "⚡ Orquestador IA · Embedding/RAG saltado por el Modelo de Decisión (0 ms).")
        ms_emb = round((time.perf_counter() - t_emb) * 1000, 1)

        # Memoria propia SOLO de esta conversación de Orquestador IA (si tuvo mensajes antiguos recortados)
        cid = data.get("conversacion_id") if isinstance(data.get("conversacion_id"), str) else None
        if cid and mensajes_ocultos:
            try:
                huellas_vis = {conversaciones_mod.huella(m) for m in messages_win}
                rec_propios = server.convs.recordar(cid, last_user_text, visibles=huellas_vis, limite=4)
                if rec_propios:
                    rag_context = "Recuerdos de esta conversación de Orquestador IA:\n" + "\n".join(rec_propios) + "\n\n" + rag_context
            except Exception:  # noqa: BLE001
                pass

        # ----------------------------------------------------- ETAPA 5: Modelo de IA cargado ejecuta todo el proyecto
        agente = enrutado["agente"]
        base_sp = (server.rags.system_prompt() or "").strip() or rag.DEFAULT_SYSTEM_PROMPT
        if "Mi Lord" not in base_sp:
            base_sp = (rag.IDENTIDAD_MATICK_MX + "\n\n" + base_sp).strip()

        guia_orquestador = (
            "\n\n[MODO ORQUESTADOR IA — PROTOCOLO DE TRABAJO COMPLETO]\n"
            "Estás operando dentro de «Orquestador IA» (espacio separado de Trabajo con acceso completo a TODAS las "
            "herramientas locales de Matick: archivos, terminal, matick_code, matick_code_agente, web, PDF/Office, 3D, Música, MCP y habilidades).\n"
            "1) Antes de tu turno, el Modelo de Decisión ya evaluó si hacía falta Embedding/RAG, eligió tu especialidad y trazó el plan inicial.\n"
            "2) SI NECESITAS DECIDIR CÓMO COMENZAR PRIMERO, qué objetivo atacar primero o qué ruta tomar ante varias opciones del proyecto, "
            "VUELVE A RECURRIR AL MODELO DE DECISIÓN llamando a la herramienta `definir_objetivo_orquestador(situacion, duda, opciones)` "
            "(o `decidir_opciones`) para que defina el objetivo concreto.\n"
            "3) Una vez definido el objetivo, SIGUE TRABAJANDO COMPLETAMENTE CON EL PROYECTO usando tus herramientas reales "
            "sin detenerte a medio camino ni pedir permiso innecesario para leer o planear; comprueba los resultados reales "
            "antes de reportar éxito y responde siempre en español de México llamando «Mi Lord» a Morlet.\n"
        )
        system_prompt = (
            base_sp
            + honestidad_modelo_fn(server)
            + mcaj.instruccion(data_root_fn(), True)
            + modelo_decision.GUIA_SISTEMA
            + agentes_mod.instrucciones(agente)
            + guia_orquestador
        )

        # Bloque de briefing del plan generado por el Modelo de Decisión para el turno actual
        pasos_txt = "\n".join(f"  {i + 1}. {p['texto']}" for i, p in enumerate(plan["pasos"]))
        obj_txt = (
            f"\n- Objetivo inicial fijado por el Modelo de Decisión: {plan['objetivo_inicial']['objetivo_es']}"
            if plan.get("objetivo_inicial") else ""
        )
        briefing_turno = (
            f"\n\n[Plan del Modelo de Decisión ({plan['motor']}, {plan['ms']:.0f} ms)]\n"
            f"- Especialista enrutado: {enrutado['agente_nombre']} ({enrutado['tipo']})\n"
            f"- Modelo IA cargado para este turno: {enrutado['modelo_nombre']} ({enrutado['accion_modelo']})\n"
            f"- Embedding/RAG: {'USADO (' + str(len(rag_sources)) + ' fuentes)' if plan['usar_embedding'] else 'SALTADO por velocidad'}\n"
            f"- Estrategia: {plan['estrategia']} · Alcance: {plan['alcance_nombre']} · Arranque: {plan['arranque_nombre']}{obj_txt}\n"
            f"- Plan sugerido:\n{pasos_txt}\n"
            "Si al explorar el proyecto tienes duda sobre cómo comenzar primero o qué objetivo priorizar, llama a `definir_objetivo_orquestador` y sigue trabajando hasta completar y verificar todo el proyecto.\n"
        )

        params = dict(data.get("parameters") or server.model_state.get().get("generation") or {})
        params = agentes_mod.parametros(agente, params)
        params["reasoning"] = params.get("reasoning") if params.get("reasoning") in ("off", "low", "medium", "high", "xhigh", "max") else "medium"

        result = run_work_turn_fn(
            server,
            modelo_activo,
            messages_win,
            params,
            system_prompt,
            (briefing_turno + "\n" + rag_context)[:11000],
            agente=agente,
            delegacion=True,
            conversacion_id=cid,
            proyecto_id=data.get("proyecto_id"),
            actor=actor,
            decision_mcp=plan["decision_agente"],
        )

        reconsultas = list(_reconsultas_lista())
        ms_total = round((time.perf_counter() - t_total) * 1000, 1)

        resumen_orquestador = {
            "etapa1_decision": etapa1_dec,
            "etapa2_embedding": {
                "usado": plan["usar_embedding"],
                "confianza": plan["embedding_confianza"],
                "motivo": plan["embedding_motivo"],
                "dominio": rag_dominio,
                "fuentes": len(rag_sources),
                "ms": ms_emb,
            },
            "etapa3_enrutador": {
                "agente_nombre": enrutado["agente_nombre"],
                "agente_icono": enrutado["agente_icono"],
                "tipo": enrutado["tipo"],
                "perfil": plan["perfil_nombre"],
                "modelo": enrutado["modelo"],
                "modelo_nombre": enrutado["modelo_nombre"],
                "accion_modelo": enrutado["accion_modelo"],
                "descargado": enrutado["descargado_nombre"],
                "motivo": enrutado["motivo_modelo"],
                "ms_cambio": enrutado["ms_cambio"],
            },
            "etapa4_plan": {
                "estrategia": plan["estrategia"],
                "alcance": plan["alcance_nombre"],
                "arranque": plan["arranque_nombre"],
                "ms": plan["ms"],
                "pasos": plan["pasos"],
            },
            "etapa5_reconsultas": reconsultas,
            "ms_total": ms_total,
        }

        salida = dict(result)
        salida["rag_sources"] = rag_sources
        salida["model"] = modelo_activo
        salida["orquestador"] = resumen_orquestador
        return salida
    finally:
        _TURNO_LOCAL.activo = False
        _TURNO_LOCAL.reconsultas = []
