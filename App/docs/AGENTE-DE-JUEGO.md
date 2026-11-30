# Estado del agente de juego de Matick

_Actualizado el 2026-11-10. Sustituye a la versión que decía que no había bucle autónomo ni mando virtual: sí los hay._

## Qué es y qué no es

El jugador autónomo vive en `MCP/servers/capacidades-matick/juegos/` y se arranca con la herramienta `juego_jugar`. Mira la ventana del juego y maneja un mando Xbox virtual o teclado + ratón.

**No es un jugador experto y no juega "cualquier juego".** Es un sistema de aprendizaje ligero: imita lo que se le grabó, explora con recompensas simples y recibe intención de un modelo de visión pequeño y lento. Lo que cambió en esta versión es que ahora se mueve con fluidez, decide rápido y mide honestamente lo que sabe.

## Tres ritmos, cada uno en su hilo

| Ritmo | Archivo | Frecuencia | Qué hace |
|---|---|---|---|
| Entradas sostenidas | `entradas.py` (`Entradas`) | 60 Hz | Mantiene palancas, gatillos, botones, teclas y ratón según un estado deseado con plazos. Nadie "pulsa, duerme y suelta". |
| Bucle rápido | `jugador.py` (`main`) | ~20 Hz | Mira el último cuadro, revisa las protecciones y decide. Si pilota la red, emite su acción completa en cada tic; si no, mantiene la acción elegida y aplica reflejos. |
| Modelo de visión | `jugador.py` (`hilo_vlm`) | 1–2 respuestas/s como mucho, a menudo menos | Solo fija objetivos e **intención** (avanzar, girar, atacar, esperar…). No pulsa nada. |

- **Mover y girar la cámara a la vez** es simplemente tener dos controles mantenidos. Las secuencias ("apuntar ya, disparar 0,4 s después") se programan con un retraso, sin dormir al bucle.
- **Cada control tiene un plazo.** Si nadie lo renueva, se suelta solo.
- **Quién pilota** se decide por tramos de ~1 s: la red local (con una probabilidad igual a su confianza medida), la intención del modelo de visión, un reflejo (girar si está atascado) o la política de exploración por recompensas.
- **La red emite la acción completa**: las dos palancas, los dos gatillos, 12 botones, 14 teclas y la velocidad del ratón (`red_juego.decidir_completa` → `jugador.orden_de_red` → `Entradas.fijar`). Las 10 "primitivas" antiguas solo quedan como etiqueta de la memoria de estados (trama).
- **Nada es específico de un juego en el código.** El prompt del modelo de visión se arma con el nombre del juego, su tipo (2D/3D), con qué se juega y su esquema de controles (`acciones.esquema_desde_perfil`). Lo particular de cada juego va en `Datasets/juegos-jugados/<Juego>/aprendizaje/ajustes.json`.

### Ajustes por juego (`ajustes.json`)

| Clave | Para qué |
|---|---|
| `ataque` | Botones que atacan (p. ej. `["A","X"]`). Solo se envían con un enemigo confirmado y sin aliados cerca. Los gatillos también están protegidos salvo que pongas `"gatillos_libres": true` (juegos de conducción, donde aceleran y frenan). |
| `defensa`, `saltar`, `interactuar` | Botón o tecla de cada rol. |
| `girar_con` | `"palanca_izq"` en juegos de control tipo tanque. |
| `dim` | `"2D"` o `"3D"` (también se puede pasar como `tipo` a `juego_jugar`). |
| `solo_con_vision` | No explorar a ciegas: actuar solo con una observación visual válida. |
| `botones_prohibidos`, `teclas` | Botones que nunca se pulsan; teclas preferidas (1) o prohibidas (−1). |
| `seguir_objetivo` | `false` para apagar el reflejo de cámara hacia el enemigo. |
| `objetivo_largo` | Texto del objetivo general que se muestra en el estado. |

Sudeki conserva su comportamiento anterior mediante su `ajustes.json` (`ataque: A, X`, `solo_con_vision: true`), ya no mediante casos especiales en el código.

## Protecciones (se revisan en cada tic del hilo de entradas, no solo al decidir)

- Solo actúa con la ventana del juego al frente; si pierde el foco, suelta todo en ese tic. 15 s sin foco = se detiene.
- Nunca envía Alt, Win, Supr, F4, Imprimir, Tab ni Esc; nunca START ni BACK del mando.
- El ratón no sale de la ventana del juego ni hace clic fuera de ella.
- Bloq Despl (Scroll Lock) o `juego_jugar_parar` = paro inmediato.
- Latido: si el bucle que decide se cuelga más de 1,5 s, el hilo suelta todo.
- Ataques (gatillos, botones de `ataque`, clics) solo con enemigo confirmado y sin aliados o NPC cerca.
- Menú de pausa o del sistema a la vista = se detiene en vez de elegir una opción.
- Al terminar, todo queda suelto.
- Solo juegos de un jugador, sin conexión y sin anti-cheat (lo valida `juegos.iniciar_jugar`). No eludir anti-cheat ni elevar privilegios.

## Frecuencias medidas

El jugador mide su ritmo real y lo deja en `datos/jugar-estado.json` (`ritmo`, `ritmo_final`), en cada `jugadas/jugada-*/jugada.jsonl` (una línea cada 5 s y `ritmo_final`) y en `politica.json`. `juego_jugar_estado` lo muestra.

| | Antes | Después |
|---|---|---|
| Decisiones | ~2 por segundo de mediana (0,3–3,7) en las 47 partidas reales guardadas de Resident Evil 2 y Sudeki | Bucle rápido a 18,1–19,6 Hz (objetivo 20) |
| Actualización de entradas | 2 por decisión (pulsar y soltar), con el bucle bloqueado mientras tanto | Hilo a 60,0 Hz reales (intervalo p95 17–20 ms) |
| Mover y cámara a la vez | Imposible: cada acción hacía `reset()` antes y después | Sí: en la prueba del hilo, 44 de 59 muestras con las dos palancas activas y 0 cortes del avance |
| Del cuadro a la entrada | No se medía con mando | p50 ≈ 23 ms, p95 41–79 ms |
| Inferencia de la red | — | p50 2,2–2,8 ms, p95 8 ms (RTX 5060) |

**Cómo se midió el "después":** en simulación. El bucle completo corrió 30 s sobre el escritorio con captura real, la red real en la GPU y el hilo de entradas real, pero con la salida a Windows sustituida por un registrador (`simular: true`). **No se probó con ningún juego abierto**, ni con el mando virtual real (ViGEmBus no respondía en el equipo durante la prueba), ni con el modelo de visión cargado a la vez (que compite por la GPU). El "antes" sale de las bitácoras reales.

## Aprendizaje

`juego_aprender` graba partidas (cuadros + controles). `juego_red_base` entrena un punto de control **base** con todas las sesiones de todos los juegos (`Datasets/juegos-jugados/_base/aprendizaje/`). `juego_red_aprender` lo afina para un juego. Un juego sin demos propias usa el base con confianza baja (25 %).

- **Validación por bloques de tiempo**, no por cuadros sueltos (los vecinos son casi iguales y falsearían el acierto).
- **Métricas por cabeza frente a una línea base** ("hacer siempre lo más común"): dispositivo, cada palanca, gatillos, botones, teclas, ratón y acción completa.
- **Balanceo**: las situaciones raras se muestrean hasta 8× más y los positivos de cada botón pesan más.
- **Aumento ligero**: brillo, contraste, desplazamiento de hasta 4 px y ruido. Sin espejo.
- **Elección de la mejor época por acierto equilibrado de las palancas.** Con la pérdida sola ganaba siempre la red que no hace nada.
- La **confianza** (qué parte del tiempo pilota la red) sale de cuánto supera a la línea base; si no la supera, casi no pilota.

### Resultados reales del 2026-11-10

Datos: 5 sesiones de 3 juegos, 2 831 cuadros a 2 por segundo. En 1 892 no hay ninguna entrada; solo 497 tienen movimiento de palanca izquierda, 159 de cámara y casi ningún botón (A 6 veces, RT 10).

Punto de control base, 392 cuadros de validación que la red no vio (red / línea base):

| Cabeza | Red | Línea base |
|---|---|---|
| Palanca izquierda, cuando el jugador la movía (51 cuadros) | 29 % | 0 % |
| Palanca izquierda, la deja quieta cuando estaba quieta | 90 % | 100 % |
| Palanca izquierda, equilibrado | 60 % | 50 % |
| Palanca derecha (cámara), cuando se movía (23 cuadros) | 0 % | 0 % |
| Gatillo LT | F1 0,36 | F1 0 |
| Botones del mando, teclas, clic | F1 0 | F1 0 |
| Acción completa idéntica | 62 % | 71 % |
| Acción completa, solo cuadros con entrada | 10 % | 0 % |

Afinado por juego (palanca izquierda equilibrada): Resident Evil 2 54 %, Resident Evil Requiem 55 % (cámara 72 %), Sudeki sin medida fiable (1 cuadro con movimiento en su validación). Confianzas resultantes: 21 %, 22 % y 15 %.

Comparación con y sin balanceo + aumento, mismos datos: 60 % frente a 57 % en la palanca izquierda equilibrada, pero la cámara salió peor (50 % frente a 60 %). Es una sola corrida por variante; la diferencia está dentro del ruido.

**Lectura honesta:** la red aprendió algo de cuándo y hacia dónde caminar y cuándo apuntar con LT, y nada de botones ni teclas. Acierta la acción exacta menos veces que "no hacer nada" porque se mueve en parte de los cuadros en que el jugador estaba quieto. Con estos datos pilota como mucho una quinta parte del tiempo; el resto lo llevan la intención del modelo de visión y la exploración.

## Lo que sigue sin funcionar o sin probar

- **Sin prueba en un juego real** de esta versión. El comportamiento en partida (si avanza mejor, si muere menos) no está medido.
- **Pocos datos y muy lentos.** A 2 cuadros por segundo no se aprenden reflejos. Grabar a `cada_seg=0.25` (el mínimo de `juego_aprender`) y varias horas por juego es lo que más ayudaría.
- **Botones y teclas**: la red no los predice; hay menos de 30 ejemplos de cada uno.
- **Cámara con ratón**: la grabadora guarda la posición absoluta del cursor, que no cambia en juegos que capturan el ratón; ese movimiento no se aprende.
- **Los cuadros grabados (960×614) pueden no coincidir con el recorte de la ventana del juego** que ve el jugador al jugar.
- **La red no recibe la intención como entrada**: la intención se superpone a su salida, no la condiciona.
- **El modelo de visión de 2 B** tarda entre 0,5 y casi 3 s por respuesta en las partidas guardadas y sus posiciones de enemigos son aproximadas. La cámara solo sigue a un enemigo con una detección de menos de 1,2 s.
- **Recompensas simples**: novedad visual, movimiento, barras de color y texto por OCR. No entiende el progreso real del juego.
- **Juegos 2D**: el esquema y los roles existen, pero no hay ninguna demo 2D grabada ni prueba en vivo.
- **Teclas**: ahora se envían con código de exploración además de tecla virtual; no está probado en un juego.

## Recuperación semántica

Matick busca automáticamente en recuerdos de partidas cuando el mensaje sugiere una consulta de juego, aprendizaje o memoria. Embedding Gemma 2 crea vectores de texto; el RAG conserva los resultados en `RAGs/indices/embeddings.sqlite3` y combina la similitud coseno con una lista BM25 de hasta 64 candidatos. En el arranque normal, el motor se precalienta en NPU si está disponible y permanece listo hasta cerrar Matick; la primera consulta todavía puede tardar al vectorizar candidatos que no estén en caché.

Esta red de embeddings recupera notas, políticas y trazas de `Datasets/juegos-jugados`. No es la política que elige botones, no entrena pesos de control y no interpreta capturas como observación visual. El jugador la usa solo para pasar recuerdos al modelo de visión.

## Steam universal + apuntado rápido (nuevo)

- **Catálogo real de Steam** (`App/cloud/matick_cloud/steam_universal.py`): lee `libraryfolders.vdf` + `appmanifest_*.acf` de *todas* tus bibliotecas y lista qué tienes instalado, con `appid` y `steam://rungameid/<appid>`. `juegos_ia.estado()` lo expone como `steam` (caché de 30 s) y al pedir «juega X» se crea solo su `aprendizaje/ajustes.json` según el género (shooter, RPG, horror, carreras, plataformas, estrategia o general), sin pisar ajustes que ya hayas puesto tú.
- **Bloqueo honesto, sin atajos:** si el juego es online/MMO o trae anti-cheat (PUBG: BATTLEGROUNDS incluido), queda como `jugable: false` con el motivo. Matick **no** va a jugar PUBG online ni a evadir anti-cheat: te arriesga la cuenta. Para ese estilo juega offline (entrenamiento, bots o el Battle Royale 3D que crea el propio Matick).
- **Apuntado del Cerebelo 300 Hz** (`Vision300HzEngine._decidir`): ya no salta al centro de la detección más confiable y dispara pegado. Ahora sigue al mismo blanco (continuidad + suavizado), predice ~50 ms hacia donde se mueve, mueve con control PD y solo dispara tras 3 tics centrado con confianza ≥ 0,40, soltando el clic (`LEFTUP`) al perder el blanco. Exploración ya no da vueltas en círculo: avanza escaneando en vaivén con strafes por tramos.
- **Lo que esto NO vuelve experto a Matick:** el detector sigue siendo un YOLO genérico (`yolo11n/yolov8n`) sobre un ROI de 320×320, sin pesos entrenados por juego; la red de imitación sigue con los datos escasos descritos arriba (botones F1 0). Rápido y universal para *empezar* cualquier offline sí; «nivel PUBG Mobile» en cualquier título, no: eso exige grabar horas por género con `juego_aprender` a `cada_seg=0.25` y afinar por juego.

## Mini Clare

El widget recolorea en pantalla los tonos blancos casi neutros del atlas de Clare a amarillo y conserva el orden de cuadros de sus animaciones. El código vive en `App/cloud/matick_cloud/web/clare.js` y el atlas está empaquetado como `App/cloud/matick_cloud/web/spritesheet-extended.png`; el widget carga ese recurso local al iniciar. La importación al almacenamiento del navegador se conserva como alternativa.
