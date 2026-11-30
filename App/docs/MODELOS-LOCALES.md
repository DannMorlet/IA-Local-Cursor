# Modelos locales de Matick

## Modelo principal

Matick selecciona como modelo local predeterminado:

- Chat y visión: `modelos/Modelos IA/Matick Gemma 4 E2B + Mexicano v4/Matick-Gemma-4-E2B-Mexicano-v4-Q4_K_M.gguf`
- Proyector de visión de ese modelo: `modelos/Modelos IA/Matick Gemma 4 E2B + Mexicano v4/mmproj-Matick-Gemma-4-E2B-Mexicano-v4-Vision-BF16.gguf`

El motor local pasa el proyector con `--mmproj` al cargar ese GGUF.

Al iniciar Matick, el backend carga Chat+Visión en segundo plano y precalienta Decisión después. Embedding Gemma 2 se inicia en paralelo: si su dispositivo está en `auto`, Matick guarda NPU cuando está disponible y, si no, CPU, para reservar la VRAM para Chat y Decisión. Embeddings en NPU o CPU permanece cargado mientras Matick esté abierto; una preferencia GPU elegida explícitamente se respeta y conserva su límite de inactividad. `MATICK_AUTOLOAD_ULTIMO=0` desactiva la autocarga de Chat y Embeddings; Decisión conserva su precalentamiento programado.

La carga de pesos usa `mmap` y la caché de archivos de Windows. DirectStorage no acelera automáticamente llama.cpp ni OpenVINO y Matick no promete una carga total en 3 segundos: la inicialización de GPU/NPU, los modelos y la memoria disponible también determinan el tiempo. Los modelos están en el NVMe del usuario, pero su velocidad real no se ha medido aquí.

## Alternativas recomendadas para RTX 5060 de 8 GB y 32 GB de RAM

En **Centro de modelos → Descubrir**, Matick ofrece estas opciones GGUF verificadas en Hugging Face. Las descargas requieren confirmación y quedan bajo `modelos/descargas`:

- **Qwen3.5-4B Q4_K_M** (2.55 GiB) + `mmproj-BF16.gguf` (0.63 GiB): recomendación equilibrada para chat y visión, con espacio de VRAM para el contexto. Al estar juntos en la misma carpeta, el motor detecta el proyector.
- **Qwen3.5-9B Q4_K_M** (5.29 GiB) + `mmproj-F16.gguf` (0.86 GiB): más capacidad con mayor demanda de memoria. El ajuste automático de llama.cpp puede descargar capas a RAM; conviene empezar con contexto moderado.

Ambos repositorios son [Qwen3.5-4B-GGUF](https://huggingface.co/unsloth/Qwen3.5-4B-GGUF) y [Qwen3.5-9B-GGUF](https://huggingface.co/unsloth/Qwen3.5-9B-GGUF). Descarga únicamente el archivo Q4_K_M y su `mmproj` correspondiente, no todas las cuantizaciones. Para video, Matick extrae cuadros para búsqueda visual; no ofrece todavía un modelo independiente de video. Whisper usa su propio motor de audio y no debe cargarse como modelo GGUF de chat.

## Complemento de embeddings para RAG

El catálogo de Matick busca esta pareja dentro de la raíz portable:

- Modelo: `modelos/Modelos IA/Embedding Gemma 2/embeddinggemma-2-Q8_0.gguf`
- Proyector complementario disponible: `modelos/Modelos IA/Embedding Gemma 2/mmproj-embeddinggemma-2-Q8_0.gguf`

El motor identifica el primer archivo como un modelo especializado de embeddings, no como modelo de chat, y presenta ambas rutas junto al modelo principal. Cuando la consulta requiere recuperar habilidades, MCP, documentos o memorias de juego, Matick genera vectores con `--embedding` y combina similitud coseno con BM25. Vectoriza primero los candidatos pertinentes y conserva la caché en `RAGs/indices/embeddings.sqlite3`. Las consultas breves que no parecen requerir conocimiento usan BM25 y no inician el modelo de embeddings.

En el arranque normal, Embedding Gemma 2 se precalienta en la NPU Intel AI Boost cuando la configuración está en `auto` y esa NPU está disponible. Esto mantiene libre la VRAM para Chat+Visión y Decisión. Si no hay NPU, usa CPU; en ambos casos permanece listo hasta cerrar Matick. Una preferencia GPU seleccionada explícitamente se respeta y el motor GPU se detiene tras tres minutos sin uso. El vector de texto no es una política de juego: no elige botones ni acciones de control.

Todos los archivos anteriores deben permanecer bajo `modelos/` dentro de Matick Studio LM para que la copia portable los encuentre. Las rutas de este documento son relativas a esa carpeta.
