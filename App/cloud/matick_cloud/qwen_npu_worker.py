import json
import sys
import time
from pathlib import Path
import openvino_genai as genai

def emitir(**datos):
    print(json.dumps(datos), flush=True)

try:
    ruta = Path(sys.argv[1])
    es_qwen = "qwen" in ruta.name.lower()
    ENTRADA = 1024   # tokens de entrada que admite la NPU (forma fija); con 512 no cabía una conversación corta
    pipe = genai.LLMPipeline(str(ruta), "NPU", MAX_PROMPT_LEN=ENTRADA, MIN_RESPONSE_LEN=128, CACHE_DIR=str(ruta.parent.parent/"cache"))
    # Prueba real con medición: sin esto un modelo que tarda segundos por token parecía «cargado y listo».
    marcas = []
    inicio = time.time()
    def medir(_trozo):
        marcas.append(time.time())
        return len(marcas) >= 8 or time.time() - inicio > 25
    salida = str(pipe.generate("Hello", max_new_tokens=8, streamer=medir)).strip()
    if not salida and not marcas:
        raise RuntimeError("La inferencia de prueba no devolvió texto.")
    tokens_s = (len(marcas) - 1) / (marcas[-1] - marcas[0]) if len(marcas) > 1 and marcas[-1] > marcas[0] else 0.0
    emitir(ok=True, muestra=salida, tokens_s=round(tokens_s, 2))
    for linea in sys.stdin:
        consulta = json.loads(linea)
        mensajes = consulta["mensajes"]
        tok = pipe.get_tokenizer()
        def preparar(historia):
            # Qwen3 razona por defecto; el bloque vacío le pide contestar directo.
            return tok.apply_chat_template(historia, add_generation_prompt=True) + ("<think>\n\n</think>\n\n" if es_qwen else "")
        # La conversación manda. Los recuerdos solo ocupan lo que sobre: antes llenaban la entrada y se tiraban
        # los mensajes de la persona, y un modelo pequeño contestaba sobre los recuerdos en vez de la pregunta.
        base = (
            "Eres Matick en la PC de Morlet («Mi Lord»). Responde en español de México, breve y directo. "
            "Matick sí crea canciones MP3/WAV con IA (ACE-Step 1.5), voces IA, modelos 3D (Blender/FreeCAD) y PDFs; nunca digas que no puede ni mandes a Suno/Udio."
        )
        memoria = " ".join(str(consulta.get("memoria") or "").split())[:700]
        historia = [{"role":"system","content":base + (" Datos de apoyo (úsalos solo si vienen al caso): " + memoria if memoria else "")}] + list(mensajes[-12:])
        while tok.encode(preparar(historia)).input_ids.shape[1] > ENTRADA - 24:
            if len(historia[0]["content"]) > len(base):
                extra = historia[0]["content"][len(base):]
                historia[0]["content"] = base + (extra[:len(extra)//2] if len(extra) > 120 else "")
            elif len(historia)>2:
                historia.pop(1)
            else:
                emitir(error="El mensaje supera el contexto disponible del modelo en la NPU.")
                break
        else:
            limite = max(16, min(200, int(consulta.get("max_tokens") or 120)))
            emitir(texto=str(pipe.generate(preparar(historia), max_new_tokens=limite)).strip())
except Exception as exc:
    emitir(error=str(exc)[:1400])
