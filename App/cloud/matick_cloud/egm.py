"""Elephant & Goldfish (EGM) dentro de Matick Studio LM, adaptado al modelo local.

Basado en la idea de google/elephant-goldfish-model (Apache-2.0): diseñar ANTES de programar y revisar el diseño
con revisores sin memoria. Aquí no se copian los prompts originales; es una implementación propia para llama.cpp:

- 🐘 Elefante: la sesión con memoria (el chat y su proyecto). Co-diseña con Morlet, NO escribe código y mantiene
  el documento de diseño (concepts_brief.md → design_draft.md).
- 🐟 Pez dorado: revisores que arrancan en blanco. Cada etapa es una petición NUEVA al modelo con solo su instrucción,
  el borrador y (en Trabajo) los archivos que el borrador menciona. Nunca ven la conversación.
  Etapas: comprensión → crítica (diseño, estructura, estilo) → preparación para implementar. Gravedad: Bloqueante,
  Mayor, Detalle. Máximo 1 re-auditoría por versión del borrador.
- Resolver: el Elefante (con memoria) responde cada hallazgo con PROPONER ARREGLO o REFUTAR y actualiza el borrador.

Los documentos viven en datos/egm/<proyecto o chat>/.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Callable

from . import envivo

ARCHIVOS = {"brief": "concepts_brief.md", "borrador": "design_draft.md", "revision": "goldfish_review_report.md",
            "resolucion": "resolution_report.md"}

ELEFANTE = (
    "MODO ELEFANTE (Elephant & Goldfish): eres la sesión con memoria de este trabajo. Tu papel es CO-DISEÑAR con Morlet "
    "antes de programar: entender el objetivo, preguntar lo que falte, proponer alternativas con pros y contras y "
    "dejar decisiones claras. NO escribas código ni ejecutes cambios en este modo (puedes leer archivos o investigar "
    "con herramientas si estás en Trabajo, solo para entender). Cuando el diseño esté maduro, sugiere «Generar borrador» "
    "y luego «Revisión Goldfish», donde revisores sin memoria pondrán a prueba el documento."
)

_BORRADOR = (
    "Eres el Elefante: la sesión que conoce toda la conversación. Escribe el DOCUMENTO DE DISEÑO de lo que se habló, "
    "en español de México y en Markdown, para que alguien SIN la conversación pueda entenderlo e implementarlo. "
    "Secciones obligatorias: # Título, ## Objetivo, ## Contexto y restricciones, ## Decisiones tomadas, "
    "## Diseño propuesto, ## Alternativas descartadas, ## Riesgos y preguntas abiertas, "
    "## Plan de implementación detallado (pasos numerados, archivos o rutas concretas, cómo se verifica cada paso). "
    "No inventes decisiones que no se tomaron: márcalas como pregunta abierta. Sin código salvo firmas o rutas cortas. "
    "Devuelve SOLO el documento."
)

_ETAPAS = [
    ("comprension", "Comprensión",
     "Eres un revisor Pez dorado: NO conoces la conversación que produjo este documento y solo cuentas con él (y con los "
     "archivos adjuntos, si hay). Primero explica en 5 a 8 viñetas qué entendiste que se va a construir y por qué. Después "
     "lista TODO lo que un implementador nuevo no podría deducir: términos sin definir, supuestos ocultos, contradicciones, "
     "datos que faltan. Cada hallazgo: «- [Bloqueante|Mayor|Detalle] Sección → problema → qué falta». Sé concreto y breve."),
    ("critica", "Crítica",
     "Eres un revisor Pez dorado antagonista: NO conoces la conversación. Ataca el diseño desde tres ángulos y sepáralos con "
     "subtítulos: ### Diseño (¿resuelve el objetivo?, casos límite, fallas, seguridad, rendimiento), ### Estructura "
     "(responsabilidades, dependencias, orden, acoplamiento) y ### Estilo (claridad, consistencia, nombres). Cada hallazgo: "
     "«- [Bloqueante|Mayor|Detalle] Sección → problema → propuesta». No repitas elogios; si algo está bien, no lo menciones."),
    ("preparacion", "Preparación para implementar",
     "Eres un revisor Pez dorado: NO conoces la conversación. Evalúa SOLO si el «Plan de implementación detallado» se puede "
     "ejecutar paso a paso por alguien nuevo: ¿cada paso dice qué archivo o ruta toca, qué cambia y cómo se verifica?, "
     "¿el orden es correcto?, ¿faltan migraciones, pruebas, respaldos o reversión? Compara con los archivos adjuntos si hay. "
     "Cada hallazgo: «- [Bloqueante|Mayor|Detalle] Paso → problema → qué agregar». Termina con una línea exacta "
     "«Veredicto: LISTO» o «Veredicto: NO LISTO»."),
]

_RESOLVER = (
    "Eres el Elefante (conoces toda la conversación). Los revisores Pez dorado, que no la conocían, revisaron tu documento. "
    "Para CADA hallazgo responde una línea «- [PROPONER ARREGLO|REFUTAR] hallazgo → por qué». Refuta solo con razones "
    "reales de la conversación. Después escribe «---» y el DOCUMENTO DE DISEÑO COMPLETO actualizado con los arreglos "
    "aceptados (mismas secciones). No escribas código."
)

_OBJETIVO_PLAN = (
    "Eres el Elefante y preparas el diseño de ejecución de un Objetivo persistente. "
    "Antes de actuar, convierte la meta en un plan breve, ordenado y comprobable. "
    "No afirmes que ya hiciste cambios ni inventes rutas, requisitos o resultados. "
    "Devuelve solo Markdown con: # Objetivo, ## Alcance y supuestos explícitos, "
    "## Pasos numerados (cada paso indica acción y evidencia esperada), "
    "## Criterios de aceptación verificables y ## Riesgos/acciones que sí requieren a Morlet. "
    "Prioriza las herramientas existentes y evita trabajo duplicado."
)

_OBJETIVO_RESOLVER = (
    "Eres el Elefante con el contexto de la meta. Revisa los informes independientes de los tres Peces dorados. "
    "Responde brevemente a cada hallazgo como PROPONER ARREGLO o REFUTAR; refuta solo si el plan lo demuestra. "
    "Después escribe `---` y el plan completo actualizado, conservando los criterios comprobables. "
    "No afirmes ejecución ni resultados. Devuelve solo la resolución y el plan actualizado."
)

_RUTA = re.compile(r'(?:`|")([A-Za-z]:\\[^`"\r\n<>|*?]+)(?:`|")|([A-Za-z]:\\[^\s`"\'<>|*?]+)')


class EGM:
    def __init__(self, data_root: Path) -> None:
        self.base = Path(data_root) / "egm"
        self.base.mkdir(parents=True, exist_ok=True)

    def carpeta(self, conv_id: str | None, proyecto_id: Any) -> Path:
        nombre = ("proyecto-%d" % proyecto_id) if type(proyecto_id) is int else ("chat-" + re.sub(r"[^A-Za-z0-9_-]", "", str(conv_id or "suelto"))[:64])
        d = self.base / nombre
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _meta(self, d: Path) -> dict[str, Any]:
        try:
            return json.loads((d / "meta.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"version": 0, "revisiones": 0}

    def _guardar_meta(self, d: Path, m: dict[str, Any]) -> None:
        (d / "meta.json").write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")

    @staticmethod
    def _guardar_atomico(ruta: Path, texto: str) -> None:
        tmp = ruta.with_suffix(ruta.suffix + ".tmp")
        tmp.write_text(texto.rstrip() + "\n", encoding="utf-8")
        tmp.replace(ruta)

    def preparar_objetivo(
        self,
        objetivo_id: str,
        objetivo: str,
        llamar: Callable[[str, str, str], str],
    ) -> dict[str, Any]:
        """Prepara un plan de objetivo, tres revisiones ciegas y la resolución del Elefante.

        `llamar` es un adaptador de chat sin herramientas. Cada revisor recibe solo el plan,
        por lo que no hereda la conversación ni la respuesta de los revisores anteriores.
        Los documentos se guardan por ID y cada etapa se puede reanudar tras un reinicio.
        """
        slug = re.sub(r"[^A-Za-z0-9_-]", "-", str(objetivo_id or "")).strip("-")[:72] or "objetivo"
        d = self.base / ("objetivo-" + slug)
        d.mkdir(parents=True, exist_ok=True)
        plan_path = d / "objective_plan.md"
        report_path = d / "objective_review_report.md"
        resolution_path = d / "objective_resolution.md"
        if plan_path.is_file() and report_path.is_file() and resolution_path.is_file():
            return {
                "plan": plan_path.read_text(encoding="utf-8")[:12000],
                "revision": report_path.read_text(encoding="utf-8")[:12000],
                "resolucion": resolution_path.read_text(encoding="utf-8")[:6000],
                "carpeta": str(d),
                "reanudado": True,
            }

        meta_path = d / "meta.json"
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            meta = {}
        if plan_path.is_file():
            plan = plan_path.read_text(encoding="utf-8").strip()[:10000]
        else:
            plan = str(llamar(
                _OBJETIVO_PLAN,
                "META ASIGNADA:\n" + str(objetivo or "").strip()[:5000],
                "🐘 Elefante prepara el plan del objetivo…",
            ) or "").strip()
            if not plan:
                raise RuntimeError("El Elefante no devolvió un plan para el objetivo.")
            plan = plan[:10000]
            self._guardar_atomico(plan_path, plan)
            meta.update(objetivo_id=slug, etapa="plan", actualizado=time.time())
            self._guardar_atomico(meta_path, json.dumps(meta, ensure_ascii=False, indent=2))

        reportes: list[str] = []
        cuenta = {"Bloqueante": 0, "Mayor": 0, "Detalle": 0}
        for clave, titulo, instruccion in _ETAPAS:
            ruta_revisor = d / ("objective_goldfish_" + clave + ".md")
            if ruta_revisor.is_file():
                texto = ruta_revisor.read_text(encoding="utf-8").strip()[:6000]
            else:
                # No se añade la conversación ni la respuesta de otro revisor: revisión a ciegas.
                texto = str(llamar(
                    instruccion,
                    "PLAN A REVISAR (único contexto):\n\n" + plan[:9000],
                    "🐟 Pececito · " + titulo + " (revisión sin historial)…",
                ) or "").strip()[:6000]
                if not texto:
                    raise RuntimeError("El revisor Pececito «%s» no devolvió hallazgos." % titulo)
                self._guardar_atomico(ruta_revisor, texto)
                meta.update(objetivo_id=slug, etapa="revision_" + clave, actualizado=time.time())
                self._guardar_atomico(meta_path, json.dumps(meta, ensure_ascii=False, indent=2))
            for gravedad in cuenta:
                cuenta[gravedad] += len(re.findall(r"\[%s\]" % gravedad, texto, re.I))
            reportes.append("## 🐟 %s\n\n%s" % (titulo, texto))

        veredicto = "LISTO" if re.search(r"veredicto:\s*listo", reportes[-1], re.I) and not cuenta["Bloqueante"] else "NO LISTO"
        informe = (
            "# Revisión Pececito del objetivo\n\n"
            "Bloqueantes: **%d** · Mayores: **%d** · Detalles: **%d** · Veredicto: **%s**\n\n"
            % (cuenta["Bloqueante"], cuenta["Mayor"], cuenta["Detalle"], veredicto)
            + "\n\n".join(reportes)
        )
        self._guardar_atomico(report_path, informe)

        if resolution_path.is_file():
            resolucion = resolution_path.read_text(encoding="utf-8").strip()[:6000]
            actualizado = plan
        else:
            bruto = str(llamar(
                _OBJETIVO_RESOLVER,
                "PLAN ACTUAL:\n\n%s\n\nINFORMES CIEGOS:\n\n%s" % (plan[:8000], informe[:9000]),
                "🐘 Elefante resuelve los hallazgos antes de ejecutar…",
            ) or "").strip()[:12000]
            resolucion, separador, actualizado = bruto.partition("---")
            resolucion = resolucion.strip() or "El plan se conserva; la respuesta de resolución fue vacía."
            actualizado = actualizado.strip() if separador else ""
            if not actualizado or len(actualizado) < 80:
                actualizado = plan
            self._guardar_atomico(resolution_path, resolucion)
            self._guardar_atomico(plan_path, actualizado)
            meta.update(objetivo_id=slug, etapa="preparado", actualizado=time.time(), veredicto=veredicto, conteo=cuenta)
            self._guardar_atomico(meta_path, json.dumps(meta, ensure_ascii=False, indent=2))

        return {
            "plan": actualizado[:10000],
            "revision": informe[:12000],
            "resolucion": resolucion[:6000],
            "veredicto": veredicto,
            "conteo": cuenta,
            "carpeta": str(d),
            "reanudado": False,
        }

    def estado(self, conv_id: str | None, proyecto_id: Any) -> dict[str, Any]:
        d = self.carpeta(conv_id, proyecto_id)
        m = self._meta(d)
        return {"carpeta": str(d), "version": m.get("version", 0), "revisiones": m.get("revisiones", 0),
                "archivos": {k: (d / v).is_file() for k, v in ARCHIVOS.items()},
                "puede_revisar": (d / ARCHIVOS["borrador"]).is_file() and m.get("revisiones", 0) < 2}

    # ------------------------------------------------------------------ llamadas al modelo
    @staticmethod
    def _llamar(server: Any, sistema: str, mensajes: list[dict[str, Any]], etiqueta: str) -> str:
        estado = server.model_state.get()
        model = estado.get("model")
        if not model:
            try:
                inv = server.local.models()
                model = next((m.get("key") for m in inv if m.get("loaded_instances") and m.get("chat_supported", True) and m.get("type") != "embedding"), None)
            except Exception:  # noqa: BLE001
                model = None
        if not model:
            raise ValueError("Carga un modelo en Matick (o envía primero una idea con el Enrutador) antes de usar Elefante y peces dorados.")
        params = dict(estado.get("generation") or {})
        params["max_output_tokens"] = 2600
        params.pop("system_prompt", None)            # el revisor no hereda la personalidad ni la memoria
        envivo.registrar("modelo", etiqueta)
        r = server.local.chat(model, mensajes, params, system_prompt=sistema, system_context=None)
        return str(r.get("content", "")).strip()

    @staticmethod
    def _historial(mensajes: list[dict[str, Any]], tope: int = 14000) -> list[dict[str, Any]]:
        """Últimos mensajes que caben, alternando user/assistant y terminando en user (formato que exige el motor)."""
        limpios = [{"role": m["role"], "content": str(m["content"])[:4000]} for m in mensajes if m.get("role") in ("user", "assistant") and str(m.get("content", "")).strip()]
        salida, total = [], 0
        for m in reversed(limpios):
            if total + len(m["content"]) > tope:
                break
            salida.insert(0, m)
            total += len(m["content"])
        while salida and salida[0]["role"] != "user":
            salida.pop(0)
        return salida

    def _adjuntos(self, borrador: str, permitir: bool) -> str:
        """En Trabajo, los peces dorados leen los archivos que el borrador menciona (texto, hasta 3 y 6,000 caracteres)."""
        if not permitir:
            return ""
        partes = []
        candidatas = [m[0] or m[1] for m in _RUTA.findall(borrador)]
        for ruta in list(dict.fromkeys(candidatas))[:6]:
            p = Path(ruta.strip().rstrip(".,;:)"))
            if p.is_file() and p.stat().st_size <= 2_000_000 and p.suffix.lower() in (".py", ".js", ".mjs", ".ts", ".cs", ".md", ".txt", ".json", ".html", ".css", ".ps1", ".java", ".kt", ".yaml", ".yml", ".toml", ".ini", ".sql"):
                try:
                    partes.append("ARCHIVO %s:\n%s" % (p, p.read_text(encoding="utf-8", errors="replace")[:2500]))
                except OSError:
                    continue
            if len(partes) >= 3:
                break
        return ("\n\n".join(partes))[:6000]

    # ------------------------------------------------------------------ acciones
    def borrador(self, server: Any, conv_id: str | None, proyecto_id: Any, mensajes: list[dict[str, Any]]) -> dict[str, Any]:
        d = self.carpeta(conv_id, proyecto_id)
        hist = self._historial(mensajes)
        if not hist:
            raise ValueError("Primero platica el diseño con el Elefante: no hay conversación para convertir en borrador.")
        contexto = ""
        try:
            contexto = server.convs.contexto(conv_id, proyecto_id, hist[-1]["content"])
        except Exception:  # noqa: BLE001
            pass
        hist = hist + [{"role": "user", "content": "Escribe ahora el documento de diseño completo de todo lo que hablamos."}] if hist[-1]["role"] == "assistant" else hist[:-1] + [
            {"role": "user", "content": hist[-1]["content"] + "\n\nCon todo lo anterior, escribe ahora el documento de diseño completo."}]
        texto = self._llamar(server, _BORRADOR + contexto, hist, "🐘 Elefante escribiendo el borrador de diseño…")
        if not texto:
            raise RuntimeError("El modelo no devolvió el borrador.")
        if (d / ARCHIVOS["borrador"]).is_file():
            (d / ("design_draft.v%d.md" % self._meta(d).get("version", 0))).write_text((d / ARCHIVOS["borrador"]).read_text(encoding="utf-8"), encoding="utf-8")
        (d / ARCHIVOS["borrador"]).write_text(texto + "\n", encoding="utf-8")
        m = self._meta(d)
        m.update(version=m.get("version", 0) + 1, revisiones=0, actualizado=time.time())
        self._guardar_meta(d, m)
        envivo.registrar("resultado", "🐘 Borrador de diseño v%d guardado en %s" % (m["version"], d / ARCHIVOS["borrador"]))
        return {"documento": texto, "archivo": str(d / ARCHIVOS["borrador"]), "version": m["version"]}

    def revisar(self, server: Any, conv_id: str | None, proyecto_id: Any, trabajo: bool) -> dict[str, Any]:
        d = self.carpeta(conv_id, proyecto_id)
        ruta = d / ARCHIVOS["borrador"]
        if not ruta.is_file():
            raise ValueError("Todavía no hay borrador. Usa «Generar borrador» primero.")
        m = self._meta(d)
        if m.get("revisiones", 0) >= 2:
            raise ValueError("Este borrador ya tuvo su revisión y su única re-auditoría. Resuelve los hallazgos y genera una versión nueva.")
        borrador = ruta.read_text(encoding="utf-8")
        adjuntos = self._adjuntos(borrador, trabajo)
        reportes, cuenta = [], {"Bloqueante": 0, "Mayor": 0, "Detalle": 0}
        for clave, titulo, instruccion in _ETAPAS:
            entrada = "DOCUMENTO A REVISAR:\n\n" + borrador[:12000] + (("\n\nARCHIVOS MENCIONADOS (solo lectura):\n\n" + adjuntos) if adjuntos else "")
            texto = self._llamar(server, instruccion, [{"role": "user", "content": entrada}],
                                 "🐟 Pez dorado · %s (sin memoria de la conversación)…" % titulo)
            for g in cuenta:
                cuenta[g] += len(re.findall(r"\[%s\]" % g, texto, re.I))
            (d / ("goldfish_%s_report.md" % clave)).write_text(texto + "\n", encoding="utf-8")
            reportes.append("## 🐟 %s\n\n%s" % (titulo, texto))
            envivo.registrar("resultado", "🐟 %s lista." % titulo)
        veredicto = "LISTO" if re.search(r"veredicto:\s*listo", reportes[-1], re.I) and not cuenta["Bloqueante"] else "NO LISTO"
        informe = ("# Revisión Goldfish · borrador v%d%s\n\nBloqueantes: **%d** · Mayores: **%d** · Detalles: **%d** · Veredicto: **%s**\n\n"
                   % (m.get("version", 1), " (re-auditoría)" if m.get("revisiones") else "", cuenta["Bloqueante"], cuenta["Mayor"], cuenta["Detalle"], veredicto)
                   + "\n\n".join(reportes))
        (d / ARCHIVOS["revision"]).write_text(informe + "\n", encoding="utf-8")
        m["revisiones"] = m.get("revisiones", 0) + 1
        self._guardar_meta(d, m)
        return {"informe": informe, "conteo": cuenta, "veredicto": veredicto, "archivo": str(d / ARCHIVOS["revision"]),
                "reauditoria_disponible": m["revisiones"] < 2}

    def resolver(self, server: Any, conv_id: str | None, proyecto_id: Any, mensajes: list[dict[str, Any]]) -> dict[str, Any]:
        d = self.carpeta(conv_id, proyecto_id)
        if not (d / ARCHIVOS["revision"]).is_file():
            raise ValueError("Primero corre la Revisión Goldfish.")
        borrador = (d / ARCHIVOS["borrador"]).read_text(encoding="utf-8")
        informe = (d / ARCHIVOS["revision"]).read_text(encoding="utf-8")
        hist = self._historial(mensajes, 9000)
        pedido = ("DOCUMENTO ACTUAL:\n\n%s\n\nHALLAZGOS DE LOS PECES DORADOS:\n\n%s" % (borrador[:9000], informe[:9000]))
        if hist and hist[-1]["role"] == "user":
            hist[-1] = {"role": "user", "content": hist[-1]["content"] + "\n\n" + pedido}
        else:
            hist.append({"role": "user", "content": pedido})
        texto = self._llamar(server, _RESOLVER, hist, "🐘 Elefante resolviendo los hallazgos…")
        respuesta, _, nuevo = texto.partition("\n---")
        (d / ARCHIVOS["resolucion"]).write_text(respuesta.strip() + "\n", encoding="utf-8")
        m = self._meta(d)
        if nuevo.strip().startswith("#") or "## " in nuevo:
            (d / ("design_draft.v%d.md" % m.get("version", 0))).write_text(borrador, encoding="utf-8")
            (d / ARCHIVOS["borrador"]).write_text(nuevo.strip() + "\n", encoding="utf-8")
            m.update(version=m.get("version", 0) + 1, revisiones=0, actualizado=time.time())
            self._guardar_meta(d, m)
        return {"resolucion": respuesta.strip(), "documento": nuevo.strip(), "version": m.get("version", 0),
                "archivo": str(d / ARCHIVOS["borrador"])}
