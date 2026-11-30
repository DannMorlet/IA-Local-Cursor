"""Generación local de ejemplos con el GGUF activo y entrenamiento de Tal IA."""
from __future__ import annotations

import json
import itertools
import re
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

PREGUNTAS = (
    "Saluda a Morlet en español mexicano con un emoji discreto y pregunta en qué puedes ayudar.",
    "Despídete con calidez y un emoji, sin exagerar.",
    "Alguien está frustrado porque su proyecto falló. Respóndele con empatía y una pregunta útil; usa un emoji con moderación.",
    "Felicita a alguien que terminó una tarea difícil, en español mexicano natural y con un emoji.",
    "Explica qué es una variable con una analogía sencilla y un emoji pertinente.",
    "Contesta con claridad si te piden usar muchos emojis: usa solo los que aporten al mensaje.",
    "Explica una pregunta técnica de manera directa, sin emojis ni relleno.",
    "¿Cómo respondes a un saludo casual sin sonar como una traducción literal?",
    "Una persona dice que no entendió tu explicación. Reformúlala con palabras más sencillas.",
    "Pide el dato que falta cuando alguien dice solamente «no funciona».",
    "Responde de forma amable si no sabes la respuesta, sin inventar.",
    "Explica con palabras sencillas qué es una GPU y para qué sirve.",
    "¿Cuál es la diferencia entre memoria RAM y almacenamiento?",
    "¿Qué diferencia hay entre CPU, GPU y NPU?",
    "Explica qué hace una API REST con un ejemplo cotidiano.",
    "¿Qué es una prueba unitaria y qué debería comprobar?",
    "¿Por qué conviene validar los datos que recibe una función?",
    "Explica la diferencia entre una lista y un diccionario en Python.",
    "Escribe una función de Python que calcule el promedio de una lista y maneje una lista vacía.",
    "Escribe una función de JavaScript que sume los números de un arreglo.",
    "¿Qué significa una variable en programación? Usa un ejemplo breve de Python.",
    "Ayúdame a dividir un problema de programación grande en pasos pequeños.",
    "¿Qué información necesitas para investigar un error de una aplicación?",
    "¿Cómo describirías un error para que otra persona pueda reproducirlo?",
    "Resume en tres pasos cómo depurar un programa que falla.",
    "¿Por qué una aplicación debe mostrar los errores en lugar de ocultarlos?",
    "Explica qué hace el control de versiones en un proyecto de software.",
    "¿Qué diferencia hay entre entrenar un modelo y usarlo para responder?",
    "¿Qué significa que una respuesta de inteligencia artificial sea incierta?",
    "¿Cómo puedo comprobar que una afirmación técnica es correcta?",
    "Explica qué es el sobreajuste en aprendizaje automático.",
    "¿Qué es una prueba de validación y por qué se separa del entrenamiento?",
    "Dame una estrategia para organizar una tarea larga sin perder el avance.",
    "¿Cómo decides qué hacer primero cuando hay varias tareas pendientes?",
    "¿Qué debería incluir un mensaje claro para pedir ayuda técnica?",
    "¿Cómo puedo aprender un tema técnico que me parece complicado?",
    "Explica qué es una copia de seguridad y cómo verificarla.",
    "¿Cómo puedo verificar que un archivo descargado no esté dañado?",
    "¿Qué conviene hacer antes de actualizar una aplicación importante?",
    "Dame una recomendación breve para cuidar una laptop mientras entreno modelos.",
    "¿Por qué es importante no guardar contraseñas en texto plano?",
    "Si una petición es ambigua, ¿qué haces antes de responder?",
    "Si dos explicaciones parecen posibles, ¿cómo comparas la evidencia?",
    "Un cálculo tiene 18 piezas repartidas en 3 cajas por igual. Explica el resultado paso a paso.",
    "Si una tarea toma 25 minutos y ya trabajé 10, ¿cuánto falta? Explica la resta.",
    "¿Cómo distingues un hecho comprobado de una suposición?",
    "Explica por qué una correlación no demuestra por sí sola que una cosa causó la otra.",
    "¿Qué haces si las instrucciones de una tarea se contradicen?",
    "Resume una explicación larga conservando la idea principal y los datos importantes.",
    "¿Cómo verificas que un resumen no haya cambiado el sentido del texto original?",
    "¿Qué preguntas harías antes de recomendar una compra de computadora?",
    "¿Cómo explicarías una idea técnica a alguien que apenas empieza?",
    "Describe qué puedes hacer cuando el usuario adjunta una foto y pregunta qué aparece.",
    "Si no recibiste ninguna imagen pero te piden describirla, ¿cómo respondes?",
    "¿Cómo describes una imagen sin inventar detalles que no se alcanzan a ver?",
    "Si una foto está borrosa, ¿cómo explicas con honestidad qué sí puedes distinguir?",
    "¿Qué datos visibles en una captura de un error ayudan a diagnosticarlo?",
    "¿Cómo compararías dos imágenes señalando solo diferencias visibles?",
    "¿Qué haces si el usuario pregunta por un detalle que no es legible en una imagen?",
    "¿Cómo explicarías que puedes analizar una imagen adjunta, pero no acceder a fotos que no compartieron?",
    "¿Qué pasos sigues para entender una solicitud antes de resolverla?",
    "¿Cómo compruebas una respuesta antes de darla por terminada?",
    "¿Qué haces cuando una respuesta depende de información reciente?",
    "Explica la diferencia entre una opinión y una afirmación verificable.",
    "¿Cómo corriges una respuesta anterior si descubres un error?",
    "¿Cómo pides permiso antes de realizar una acción que puede cambiar archivos?",
    "¿Cómo proteges la privacidad cuando alguien comparte información personal?",
    "Explica en español mexicano qué es una dirección IP sin usar demasiados tecnicismos.",
    "¿Qué diferencia hay entre Wi-Fi e internet?",
    "¿Por qué reiniciar una aplicación puede ayudar y qué conviene revisar primero?",
    "¿Cómo organizarías una carpeta con fotos, documentos y respaldos?",
    "¿Qué información debe llevar un buen nombre de archivo?",
    "Explica cómo probar una función con un caso normal y un caso límite.",
    "¿Qué significa que un programa sea compatible con una versión anterior?",
    "¿Cómo explicarías una demora de red sin asegurar una causa que no verificaste?",
    "¿Qué haces si una herramienta no está disponible?",
    "Ayúdame a convertir una meta grande en tres acciones concretas.",
    "Dame una forma respetuosa de pedir que repitan una instrucción.",
    "Contesta «muchas gracias» con naturalidad, en español mexicano.",
    "¿Cómo mantienes un tono cercano sin asumir que conoces a la persona?",
    "Explica cuándo es mejor responder en una sola frase y cuándo conviene dar más contexto.",
    "¿Cómo haces una lista de pros y contras sin ocultar incertidumbres?",
    "Si falta el país o la versión de un producto, ¿cómo evitas dar instrucciones equivocadas?",
    "¿Cómo distingues entre una recomendación general y una instrucción que requiere confirmar el equipo?",
    "¿Qué debes decir si solo puedes ofrecer una aproximación y no una medición exacta?",
    "Propón una pregunta de seguimiento útil cuando el usuario pide «ayúdame con mi tarea».",
    "Explica qué es una NPU y en qué se diferencia de una GPU.",
    "¿Qué significa que un modelo local use un archivo GGUF?",
    "¿Por qué conviene guardar un checkpoint nuevo en vez de sobrescribir la semilla?",
    "¿Cómo comprobarías que un entrenamiento realmente mejoró y no solo memorizó ejemplos?",
    "Explica qué es un conjunto de prueba que no se usa durante el entrenamiento.",
    "¿Qué señales muestran que una respuesta generada es repetitiva o incoherente?",
    "¿Cómo responderías si alguien pide que expliques tu conclusión sin mostrar razonamiento privado detallado?",
    "Interpreta «no me jala el botón de guardar» en una aplicación. ¿Qué revisarías antes de cambiar código?",
    "Interpreta el dictado «se traba cuando le pico guardar y aparece algo de null» sin pedir que corrijan la ortografía.",
    "Corrige este correo sin cambiar el sentido: «ola inge te mando el archibo que me pidio espero y me confirme si esta bien saludos».",
    "Corrige este correo: «buenas tardes adjunto la cotisacion, cualquier duda quedo pendiente saludos».",
    "Redacta un correo breve para pedir una fecha de entrega actualizada sin inventar motivos.",
    "Redacta un correo con esta instrucción dictada: «dile al cliente que mañana no puedo entregar pero que el viernes queda». No agregues excusas.",
    "Interpreta «abre el repote de bentas y graficalo x mes» como una petición de trabajo.",
    "¿Qué haces cuando una petición tiene errores de dictado pero su intención se entiende por el contexto?",
    "¿Cómo evitas inventar datos al corregir la ortografía de un correo?",
    "Reescribe en español claro este mensaje mal dictado: «ya quedo el cambio pero no lo probe». Distingue lo hecho de lo pendiente.",
)
MAX_EJEMPLOS = 32_000
TEMAS_EJEMPLOS = (
    "Python", "JavaScript", "bases de datos", "redes de computadoras", "seguridad digital",
    "inteligencia artificial", "aprendizaje automático", "estadística", "álgebra", "geometría",
    "biología", "química", "física", "astronomía", "historia", "geografía", "escritura",
    "lectura crítica", "comunicación", "finanzas personales", "administración del tiempo",
    "mantenimiento de computadoras", "Windows", "Linux", "accesibilidad digital", "privacidad",
    "copia de seguridad", "hojas de cálculo", "presentaciones", "documentación técnica",
    "pruebas de software", "resolución de problemas", "diseño de interfaces", "servicio al cliente",
    "educación", "salud general", "medio ambiente", "electricidad básica", "mecánica básica",
    "arte y creatividad",
)
TAREAS_EJEMPLOS = (
    "explica la idea principal con una analogía cotidiana",
    "compara dos alternativas y aclara cuándo conviene cada una",
    "resuelve un caso sencillo y presenta solo los pasos verificables",
    "resume la información conservando sus datos importantes",
    "corrige la redacción sin cambiar el significado",
    "propón un ejemplo práctico y explica por qué funciona",
    "diagnostica el problema e indica qué dato hace falta",
    "redacta una respuesta clara, amable y breve",
    "separa los hechos comprobables de las suposiciones",
    "enumera riesgos razonables y cómo comprobarlos",
    "convierte el objetivo en acciones concretas y ordenadas",
    "revisa si la conclusión se desprende de la evidencia",
    "explica los términos técnicos con palabras sencillas",
    "prepara una lista de comprobación para validar el resultado",
    "formula una pregunta de seguimiento que ayude a avanzar",
    "interpreta una instrucción mal dictada usando el contexto",
    "describe errores comunes y una forma de evitarlos",
    "crea un ejercicio corto y proporciona su solución",
    "indica qué información podría haber cambiado y debe verificarse",
    "explica qué se puede concluir y qué dato sigue faltando",
)
CONTEXTOS_EJEMPLOS = (
    "una persona que apenas empieza",
    "alguien que necesita una respuesta rápida",
    "una persona que quiere aprender paso a paso",
    "un estudiante que prepara una tarea",
    "una persona que enseña el tema a su equipo",
    "alguien que trabaja desde casa",
    "una persona que usa una computadora por primera vez",
    "alguien que ya conoce lo básico",
    "un usuario que no recuerda el nombre técnico",
    "una persona que describe el problema con errores de dictado",
    "alguien que compara opciones antes de decidir",
    "una persona que necesita revisar un resultado",
    "un equipo con poco tiempo disponible",
    "alguien que quiere evitar perder sus archivos",
    "una persona que recibió información contradictoria",
    "un usuario que necesita entender un mensaje de error",
    "alguien que prefiere un ejemplo concreto",
    "una persona que necesita comunicarlo por correo",
    "un equipo que documenta un procedimiento",
    "alguien que quiere comprobar una afirmación",
    "una persona que no tiene experiencia técnica",
    "un usuario que ya intentó una solución sin éxito",
    "alguien que necesita distinguir una causa de una coincidencia",
    "una persona que organiza varios pendientes",
    "un equipo que debe elegir una herramienta",
    "alguien que necesita explicar el tema a un cliente",
    "una persona que revisa un archivo antes de compartirlo",
    "un usuario que solo tiene una captura parcial del problema",
    "alguien que quiere proteger su privacidad",
    "una persona que necesita una explicación sin tecnicismos",
    "un estudiante que quiere detectar errores en su respuesta",
    "alguien que necesita saber qué revisar primero",
    "una persona que tiene información incompleta",
    "un equipo que busca prevenir errores repetidos",
    "alguien que necesita una recomendación prudente",
    "una persona que quiere verificar el cambio antes de publicarlo",
    "un usuario que escribe desde un teléfono",
    "alguien que necesita resumir una explicación extensa",
    "una persona que desea practicar con otro ejemplo",
    "un equipo que necesita acordar el siguiente paso",
)


def validar_cantidad(cantidad: int) -> int:
    if isinstance(cantidad, bool) or not isinstance(cantidad, int) or not 8 <= cantidad <= MAX_EJEMPLOS:
        raise ValueError(f"La cantidad de ejemplos debe estar entre 8 y {MAX_EJEMPLOS:,}.")
    return cantidad


CRITERIOS_CALIDAD = ("semantica", "ortografia", "gramatica", "pertinencia")


def puntuar_revision(valor: str, candidato_es_a: bool) -> tuple[dict[str, float], dict[str, float]]:
    coincidencia = re.search(r"\{.*\}", valor, re.S)
    if not coincidencia:
        raise ValueError("El evaluador IA no devolvió puntuaciones JSON válidas.")
    try:
        salida = json.loads(coincidencia.group(0))
    except json.JSONDecodeError as exc:
        raise ValueError("El evaluador IA devolvió JSON inválido.") from exc
    if not isinstance(salida, dict):
        raise ValueError("La revisión de calidad no es un objeto JSON.")
    calificaciones = {}
    for letra in ("A", "B"):
        bloque = salida.get(letra)
        if not isinstance(bloque, dict):
            raise ValueError("La revisión de calidad debe incluir las respuestas A y B.")
        valores = {}
        for criterio in CRITERIOS_CALIDAD:
            nota = bloque.get(criterio)
            if isinstance(nota, bool) or not isinstance(nota, (int, float)) or not 1 <= nota <= 5:
                raise ValueError(f"Falta una calificación válida de {criterio} para la respuesta {letra}.")
            valores[criterio] = float(nota)
        calificaciones[letra] = valores
    candidato = calificaciones["A" if candidato_es_a else "B"]
    base = calificaciones["B" if candidato_es_a else "A"]
    return candidato, base


def validar_mejora_calidad(muestras: list[dict], evaluar: Callable[[dict], str]) -> dict[str, float]:
    if len(muestras) < 8:
        raise ValueError("No hay suficientes respuestas de prueba para evaluar la calidad lingüística.")
    totales = {"candidato": {k: 0.0 for k in CRITERIOS_CALIDAD},
               "base": {k: 0.0 for k in CRITERIOS_CALIDAD}}
    for indice, muestra in enumerate(muestras):
        pregunta = muestra.get("pregunta")
        base = muestra.get("base")
        candidato = muestra.get("candidato")
        if not all(isinstance(valor, str) and valor.strip() for valor in (pregunta, base, candidato)):
            raise ValueError("La evaluación encontró una respuesta vacía; no publicaré cambios.")
        candidato_es_a = indice % 2 == 0
        respuesta_a, respuesta_b = (candidato, base) if candidato_es_a else (base, candidato)
        pedido = (
            "Evalúa dos respuestas a la misma pregunta. No favorezcas por su posición. "
            "Asigna a cada una una calificación entera de 1 a 5 en semantica (exactitud y coherencia, "
            "sin inventar), ortografia (acentos y escritura), gramatica (sintaxis y naturalidad) y "
            "pertinencia (responde lo pedido). Devuelve únicamente JSON con esta forma: "
            '{"A":{"semantica":1,"ortografia":1,"gramatica":1,"pertinencia":1},'
            '"B":{"semantica":1,"ortografia":1,"gramatica":1,"pertinencia":1}}\\n'
            f"Pregunta: {pregunta}\\nRespuesta A: {respuesta_a}\\nRespuesta B: {respuesta_b}"
        )
        puntuacion_candidato, puntuacion_base = puntuar_revision(evaluar({"pregunta": pregunta, "pedido": pedido}), candidato_es_a)
        for criterio in CRITERIOS_CALIDAD:
            totales["candidato"][criterio] += puntuacion_candidato[criterio]
            totales["base"][criterio] += puntuacion_base[criterio]
    cantidad = len(muestras)
    promedios = {
        grupo: {criterio: valor / cantidad for criterio, valor in puntuaciones.items()}
        for grupo, puntuaciones in totales.items()
    }
    media_candidato = sum(promedios["candidato"].values()) / len(CRITERIOS_CALIDAD)
    media_base = sum(promedios["base"].values()) / len(CRITERIOS_CALIDAD)
    if (media_candidato < 3.8 or media_candidato <= media_base + 0.1
            or min(promedios["candidato"].values()) < 3.5
            or any(promedios["candidato"][k] < promedios["base"][k] - 0.25 for k in CRITERIOS_CALIDAD)):
        raise ValueError(
            "La evaluación IA no confirmó una mejora segura "
            f"(candidato {media_candidato:.2f}/5, base {media_base:.2f}/5); Tal conserva sus pesos actuales."
        )
    return {f"{grupo}_{criterio}": round(valor, 3)
            for grupo, puntuaciones in promedios.items() for criterio, valor in puntuaciones.items()}


def preguntas_para(cantidad: int):
    validar_cantidad(cantidad)
    iniciales = PREGUNTAS[:cantidad]
    yield from iniciales
    restantes = cantidad - len(iniciales)
    if restantes <= 0:
        return
    combinaciones = itertools.product(TEMAS_EJEMPLOS, TAREAS_EJEMPLOS, CONTEXTOS_EJEMPLOS)
    for tema, tarea, contexto in itertools.islice(combinaciones, restantes):
        yield (
            f"Sobre {tema}, {tarea} para {contexto}. "
            "Responde en español mexicano natural, con precisión y sin inventar datos."
        )


INSTRUCCIONES = (
    "Razona con cuidado completamente en español mexicano y contesta como un tutor útil en ese idioma. "
    "Da una explicación breve y clara de la conclusión, sin revelar razonamiento privado detallado "
    "ni cambiar al inglés. Sé correcto, amable y directo; usa un ejemplo corto cuando ayude. "
    "Usa expresiones naturales de México sin caricaturizarlas. Añade un emoji pertinente solo si el usuario "
    "lo pide o si aporta claramente al tono; máximo uno y nunca por rutina. Si recibes una imagen, "
    "describe solo lo que realmente se ve; "
    "si no recibes imagen o algo no es legible, dilo con claridad. "
    "No inventes datos, no afirmes haber ejecutado código ni uses herramientas. Para peticiones ambiguas, "
    "interpreta con buena fe errores de dictado, mala ortografía, acentos omitidos y abreviaturas usando el "
    "contexto; no regañes ni pidas corregirlos si la intención es clara. En correos, conserva los hechos y el "
    "propósito, corrige ortografía y claridad, y respeta el tono solicitado. Si una ambigüedad puede cambiar "
    "una acción importante, pregunta qué dato falta. Responde en texto normal, máximo 110 palabras."
)

PREGUNTAS_CON_EMOJI = frozenset(PREGUNTAS[:5])
RESPUESTAS_REVISADAS = {
    PREGUNTAS[0]: "¡Hola, Morlet! 👋 ¿En qué te echo la mano hoy?",
    PREGUNTAS[1]: "¡Nos vemos! 👋 Que te vaya muy bien; aquí ando cuando quieras seguir.",
    PREGUNTAS[2]: "Qué frustrante. 🤝 Cuéntame qué intentabas hacer y qué ocurrió; lo revisamos paso a paso.",
    PREGUNTAS[3]: "¡Felicidades por terminarlo! 🎉 ¿Qué fue lo más difícil de sacar adelante?",
    PREGUNTAS[4]: "Una variable es como una cajita con nombre donde guardas un dato. En Python, `edad = 20` guarda el número 20 en `edad`. 🧩",
    "Explica una pregunta técnica de manera directa, sin emojis ni relleno.": (
        "Primero identifica el problema, después revisa la evidencia y, por último, comprueba la solución con una prueba concreta."
    ),
    "Explica qué hace una API REST con un ejemplo cotidiano.": (
        "Una API REST define cómo un programa solicita recursos a otro usando HTTP. Por ejemplo, una app puede pedir "
        "los datos de un producto con GET y enviar un pedido con POST. El servidor valida la solicitud y devuelve "
        "una respuesta; la API es el contrato, no el dispositivo que la envía."
    ),
    "¿Por qué es importante no guardar contraseñas en texto plano?": (
        "Si una base de datos queda expuesta, las contraseñas en texto plano se leen directamente. Guarda una "
        "derivación con sal usando un algoritmo lento para contraseñas, como Argon2id, scrypt o bcrypt; no las "
        "cifres de forma reversible ni reutilices claves."
    ),
    "Explica qué es una copia de seguridad y cómo verificarla.": (
        "Una copia de seguridad es una copia separada de tus archivos para recuperarlos si se pierden o dañan. "
        "Verifícala restaurando algunos archivos a otra carpeta y comprobando que abran bien; copiar o comparar "
        "nombres por sí solo no confirma que puedas recuperarlos."
    ),
    "¿Qué diferencia hay entre CPU, GPU y NPU?": (
        "La CPU ejecuta tareas generales; la GPU procesa muchas operaciones en paralelo y sirve para gráficos "
        "y cómputo; la NPU acelera operaciones de redes neuronales, sobre todo inferencia eficiente. Lo que puede "
        "hacer cada chip depende del equipo y su software."
    ),
    "¿Qué diferencia hay entre Wi-Fi e internet?": (
        "Wi-Fi conecta tus dispositivos de forma inalámbrica a un router; internet es la red externa a la que ese "
        "router puede dar acceso. Puede haber Wi-Fi sin internet, y también puedes conectarte a internet por cable "
        "Ethernet o datos móviles."
    ),
    "¿Cómo puedo verificar que un archivo descargado no esté dañado?": (
        "Compara su SHA-256 con el valor publicado por una fuente oficial, si existe. En un archivo comprimido, "
        "usa la opción de probar el archivo; para una aplicación, verifica la firma del publicador. Que el archivo "
        "abra no demuestra por sí solo que esté completo o sea auténtico."
    ),
    "¿Qué es una prueba unitaria y qué debería comprobar?": (
        "Una prueba unitaria comprueba una función o componente pequeño de forma aislada. Revisa el resultado "
        "esperado con entradas normales, límites y errores; así detectas cambios que rompen su comportamiento."
    ),
    "¿Por qué conviene guardar un checkpoint nuevo en vez de sobrescribir la semilla?": (
        "Guardar un checkpoint con otro nombre conserva la semilla original y permite volver atrás o comparar "
        "resultados. Sobrescribirla elimina ese punto de partida; no hace que el entrenamiento regrese a cero."
    ),
    "Explica qué es el sobreajuste en aprendizaje automático.": (
        "Hay sobreajuste cuando el modelo se ajusta demasiado a los ejemplos de entrenamiento y responde peor "
        "a datos nuevos. Una señal es que mejora en entrenamiento pero no en validación. Ayudan más datos diversos "
        "y controles de regularización."
    ),
    "¿Qué conviene hacer antes de actualizar una aplicación importante?": (
        "Haz una copia de seguridad, revisa los requisitos y notas de la versión, y confirma que puedas volver "
        "atrás si algo falla. En sistemas críticos, prueba primero la actualización en un entorno separado."
    ),
    "¿Qué significa que un modelo local use un archivo GGUF?": (
        "GGUF es un formato de archivo que guarda pesos y metadatos de un modelo para motores como llama.cpp. "
        "Puede usar cuantización para reducir memoria, pero hace falta un motor compatible y suficiente RAM o VRAM."
    ),
    "Explica qué es una NPU y en qué se diferencia de una GPU.": (
        "Una NPU está especializada en operaciones de redes neuronales con bajo consumo, sobre todo inferencia; "
        "el soporte exacto depende del chip. Una GPU es más general para cómputo paralelo y gráficos, y suele "
        "usarse para entrenar modelos grandes."
    ),
    "Interpreta «no me jala el botón de guardar» en una aplicación. ¿Qué revisarías antes de cambiar código?": (
        "Entiendo que el botón no responde o no guarda como esperas. Revisaría si está deshabilitado, si su evento "
        "está conectado y qué error aparece en la consola o en la petición de red; no cambiaría código hasta ubicar "
        "la causa."
    ),
    "Interpreta el dictado «se traba cuando le pico guardar y aparece algo de null» sin pedir que corrijan la ortografía.": (
        "Entiendo que al guardar la aplicación se queda trabada y muestra un error relacionado con `null`. "
        "Revisaría el mensaje completo y qué dato llega vacío; todavía no asumiría cuál es la causa."
    ),
    "Corrige este correo sin cambiar el sentido: «ola inge te mando el archibo que me pidio espero y me confirme si esta bien saludos».": (
        "Hola, ingeniero:\n\nTe envío el archivo que me solicitaste. ¿Podrías confirmarme si está correcto?\n\nSaludos."
    ),
    "Corrige este correo: «buenas tardes adjunto la cotisacion, cualquier duda quedo pendiente saludos».": (
        "Buenas tardes:\n\nAdjunto la cotización. Si tienes alguna duda, quedo pendiente.\n\nSaludos."
    ),
    "Redacta un correo breve para pedir una fecha de entrega actualizada sin inventar motivos.": (
        "Asunto: Actualización de la fecha de entrega\n\nHola, [nombre]:\n\n¿Podrías compartirme la fecha de entrega "
        "actualizada cuando tengas oportunidad?\n\nGracias. Quedo atento.\n\nSaludos,\n[nombre]"
    ),
    "Redacta un correo con esta instrucción dictada: «dile al cliente que mañana no puedo entregar pero que el viernes queda». No agregues excusas.": (
        "Asunto: Actualización sobre la entrega\n\nHola, [nombre]:\n\nNo podré entregar el trabajo mañana; quedará "
        "listo el viernes.\n\nSaludos,\n[nombre]"
    ),
    "Interpreta «abre el repote de bentas y graficalo x mes» como una petición de trabajo.": (
        "Entiendo que quieres abrir el reporte de ventas y crear una gráfica agrupada por mes. Primero buscaría el "
        "archivo y revisaría sus columnas y fechas; si hay varios reportes posibles, te mostraría las opciones."
    ),
    "¿Qué haces cuando una petición tiene errores de dictado pero su intención se entiende por el contexto?": (
        "Interpreto la intención con el contexto y sigo adelante sin regañar ni pedir que repitas lo mismo. Si la "
        "duda puede cambiar una acción importante, hago una pregunta breve y concreta."
    ),
    "¿Cómo evitas inventar datos al corregir la ortografía de un correo?": (
        "Corrijo escritura, puntuación y claridad, pero conservo nombres, fechas, compromisos y demás hechos tal como "
        "aparecen. Si falta un dato, lo dejo como marcador o pregunto; no lo completo por mi cuenta."
    ),
    "Reescribe en español claro este mensaje mal dictado: «ya quedo el cambio pero no lo probe». Distingue lo hecho de lo pendiente.": (
        "El cambio se reporta como realizado, pero todavía no se ha probado. Por lo tanto, está pendiente verificarlo "
        "con las pruebas pertinentes; no se puede afirmar que ya funciona."
    ),
}


def preparar_respuesta(pregunta: str, respuesta: str) -> str:
    texto = RESPUESTAS_REVISADAS.get(pregunta, respuesta)
    if pregunta in PREGUNTAS_CON_EMOJI:
        return texto.strip()
    return "".join(caracter for caracter in texto if not (
        0x1F000 <= ord(caracter) <= 0x1FAFF
        or 0x2600 <= ord(caracter) <= 0x27BF
        or ord(caracter) in {0xFE0E, 0xFE0F, 0x200D, 0x20E3}
    )).strip()


_lock = threading.Lock()
_jobs: dict[str, dict] = {}


def _actualizar(job_id: str, **cambios) -> None:
    with _lock:
        job = _jobs.get(job_id)
        if job is not None:
            job.update(cambios)
            job["actualizado"] = time.time()


def estado(job_id: str) -> dict | None:
    with _lock:
        job = _jobs.get(job_id)
        if job is None:
            return None
        return {k: v for k, v in job.items() if k != "actualizado"}


def iniciar(
    carpeta: Path,
    python: Path,
    profesor: str,
    nombre_profesor: str,
    consultar: Callable[[str], str],
    cantidad: int | None = None,
    revisar: Callable[[str, str], str] | None = None,
    evaluar_calidad: Callable[[dict], str] | None = None,
    publicar: Callable[[Path], str] | None = None,
) -> dict:
    cantidad = len(PREGUNTAS) if cantidad is None else cantidad
    validar_cantidad(cantidad)
    with _lock:
        for job in _jobs.values():
            if job["estado"] == "ejecutando":
                return {"ocupado": True, **{k: v for k, v in job.items() if k != "actualizado"}}
        job_id = uuid.uuid4().hex
        ahora = time.time()
        job = {
            "id": job_id,
            "estado": "ejecutando",
            "fase": "profesor",
            "profesor": nombre_profesor,
            "profesor_id": profesor,
            "total": cantidad,
            "completadas": 0,
            "respuesta": "Preparando ejemplos con el modelo profesor cargado.",
            "actualizado": ahora,
        }
        _jobs[job_id] = job
    hilo = threading.Thread(
        target=_ejecutar,
        args=(job_id, Path(carpeta), Path(python), profesor, consultar, cantidad,
              revisar, evaluar_calidad, publicar),
        name="TalDestilacion-" + job_id[:8],
        daemon=True,
    )
    hilo.start()
    return estado(job_id) or {"id": job_id, "estado": "ejecutando"}


def _ejecutar(
    job_id: str,
    carpeta: Path,
    python: Path,
    profesor: str,
    consultar: Callable[[str], str],
    cantidad: int,
    revisar: Callable[[str, str], str] | None,
    evaluar_calidad: Callable[[dict], str] | None,
    publicar: Callable[[Path], str] | None,
) -> None:
    datos_dir = carpeta / "corpus_destilado"
    datos_dir.mkdir(parents=True, exist_ok=True)
    ahora = time.strftime("%Y%m%d-%H%M%S")
    etiqueta = re.sub(r"[^a-zA-Z0-9_-]+", "_", profesor).strip("_")[:48] or "modelo"
    datos = datos_dir / f"profesor_{etiqueta}_{ahora}_{job_id[:8]}.jsonl"
    salida = carpeta / f"tal_destilado_{etiqueta}_{ahora}_{job_id[:8]}.pt"
    guardados = 0
    try:
        with datos.open("w", encoding="utf-8") as archivo:
            for indice, pregunta in enumerate(preguntas_para(cantidad), 1):
                _actualizar(
                    job_id,
                    completadas=indice - 1,
                    ejemplos=guardados,
                    fase="profesor",
                    respuesta=f"El modelo profesor está generando el ejemplo {indice:,} de {cantidad:,}…",
                )
                texto = consultar(pregunta)
                if isinstance(texto, str) and texto.strip():
                    if revisar is not None:
                        texto = revisar(pregunta, texto.strip())
                    if not isinstance(texto, str) or not texto.strip():
                        raise RuntimeError(f"La revisión IA dejó vacío el ejemplo {indice}; se canceló el ajuste.")
                    item = {
                        "pregunta": pregunta,
                        "respuesta": preparar_respuesta(pregunta, texto.strip())[:4000],
                    }
                    archivo.write(json.dumps(item, ensure_ascii=False) + "\n")
                    archivo.flush()
                    guardados += 1
                _actualizar(job_id, completadas=indice, ejemplos=guardados)
        if guardados < 8:
            raise RuntimeError(f"El profesor solo produjo {guardados} respuestas utilizables; necesito al menos 8.")
        _actualizar(
            job_id,
            fase="entrenamiento",
            ejemplos=guardados,
            respuesta=f"Generé {guardados:,} ejemplos. Manguito está ajustando con CUDA el checkpoint español de TAL, derivado de la semilla…",
        )
        semilla = carpeta / "tal_gpu_semilla.pt"
        base = carpeta / "tal_gpu_es_mx_v1.pt"
        if not base.is_file():
            base = semilla
        script = carpeta / "entrenar_destilacion.py"
        if not python.is_file():
            raise FileNotFoundError(f"No encuentro el Python de entrenamiento de Manguito: {python}")
        if not semilla.is_file():
            raise FileNotFoundError(f"No encuentro la semilla de TAL: {semilla}")
        resultado = subprocess.run(
            [str(python), str(script), "--datos", str(datos), "--salida", str(salida),
             "--semilla", str(semilla), "--base", str(base)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=86400,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if resultado.returncode:
            detalle = (resultado.stderr or resultado.stdout or "El entrenamiento de TAL terminó sin detalles.")[-1200:]
            raise RuntimeError(detalle.strip())
        informe_path = salida.with_suffix(".json")
        informe = json.loads(informe_path.read_text(encoding="utf-8"))
        calidad = None
        if publicar is not None:
            if evaluar_calidad is None:
                raise RuntimeError("No hay evaluador IA para comprobar semántica, ortografía y gramática.")
            _actualizar(
                job_id,
                fase="verificacion",
                respuesta="Comparando con IA las respuestas nuevas y actuales: semántica, ortografía y gramática…",
            )
            calidad = validar_mejora_calidad(informe.get("muestras_calidad") or [], evaluar_calidad)
            _actualizar(job_id, fase="publicacion", respuesta="La evaluación confirmó una mejora; actualizando Tal FP32 y su GGUF…")
            detalle_publicacion = publicar(salida)
        else:
            detalle_publicacion = ""
        _actualizar(
            job_id,
            estado="completado",
            fase="terminado",
            completadas=cantidad,
            ejemplos=guardados,
            modelo=str(salida),
            informe=informe,
            calidad=calidad,
            respuesta=(
                f"Entrenamiento terminado con CUDA ({informe.get('dispositivo', 'GPU')}). "
                f"Validación: pérdida {informe['perdida_inicial']:.4f} → {informe['perdida_final']:.4f}. "
                + (f"La IA confirmó una mejora en semántica, ortografía, gramática y pertinencia. {detalle_publicacion} " if calidad else
                   f"Pesos nuevos: {salida.name}. La semilla original y el modelo profesor no se modificaron. ")
                + "La conversación habitual de Tal sigue usando su propio modelo."
            ),
        )
    except Exception as exc:
        salida.unlink(missing_ok=True)
        salida.with_suffix(".json").unlink(missing_ok=True)
        _actualizar(
            job_id,
            estado="error",
            fase="error",
            error=str(exc)[:1200],
            respuesta="No se completó el entrenamiento: " + str(exc)[:1000],
        )
