# Matick Studio LM: WebView, cámara y control local de PC

Fecha de revisión: 2 de diciembre de 2026.

## Qué quedó integrado

### Vista previa web dentro de Matick

La interfaz incluye una pestaña «Vista web» con barra de dirección, controles para abrir archivos HTML/CSS/JS locales, ajuste de tamaño y un marco aislado para la vista previa. El controlador se sirve desde `/app/webview-preview.js`.

La navegación acepta sitios HTTPS y direcciones HTTP de loopback. Bloquea protocolos inseguros y HTTP remoto. Las vistas previas HTML locales usan un `iframe` aislado con CSP que bloquea conexiones de red y acceso al origen de Matick; cada archivo local tiene un límite de 2 MB.

La vista ahora también incluye el buscador de Nube IA. Matick consulta su API de búsqueda y muestra hasta tres fuentes con un botón «Ver aquí» para abrirlas en el mismo visor. Si Nube IA no responde o no devuelve fuentes, Matick intenta su buscador local multifuente. Las consultas se validan (máximo 300 caracteres), las URL se filtran y los títulos y resúmenes se insertan como texto seguro. La consulta se envía al servicio público de Nube IA; la base se puede configurar con `MATICK_NUBE_BASE`.

Comprobación en la ventana de escritorio viva: Windows UI Automation encontró los botones «Vista previa web» y «Vista web». La lectura no cambió la conversación abierta.

### Cámara de J.A.R.V.I.S.

La cámara `Web Camera` aparece en Windows y el permiso de Matick está encendido. El FFmpeg incluido detectaba el dispositivo, pero no recibía cuadros. Se agregó un worker que usa OpenCV del entorno local ya instalado en Matick y mantiene FFmpeg como respaldo. Conserva el índice original de la cámara seleccionada, redimensiona el JPEG y no guarda cuadros en disco.

En esta revisión, la cámara física «Web Camera» se detectó y el módulo real obtuvo un JPEG válido de 8,787 bytes. La captura no se guardó en disco y el flujo se detuvo al terminar. Esto confirma que el backend del proyecto puede leer la cámara, pero aún falta confirmar la imagen dentro de J.A.R.V.I.S. en la ventana de escritorio y el permiso del navegador integrado.

### Control de la PC

Matick ya cuenta con lectura semántica de ventanas y controles mediante Windows UI Automation, y respaldo visual/OCR para superficies que no exponen controles accesibles. Las acciones deben verificarse leyendo de nuevo el estado de la interfaz. El reconocimiento visual con UI-TARS, ShowUI y OmniParser queda bajo demanda; no hace falta mantenerlos cargados cuando no se usan.

La revisión de [Agent S](https://github.com/simular-ai/agent-s), [Windows-Use](https://github.com/Jeomon/Windows-Use) y [LM Studio Bionic](https://lmstudio.ai/blog/introducing-lm-studio-bionic) sirvió para contrastar el ciclo de percepción–acción–verificación, el uso de controles semánticos y la vista previa aislada. Se documentan patrones; no se copió código de esos proyectos ni se añadió otro motor grande.

Los modelos locales pequeños pueden ganar precisión operativa con herramientas, contexto, pasos y verificaciones. Eso no garantiza que tengan la misma capacidad general que GPT‑6.2 Astra o Claude Code.

## Limpieza revisada

Los registros locales de inferencia muestran uso de los grupos de modelos instalados, así que no se eliminó ningún peso de modelo. UI-TARS, ShowUI, OmniParser, llama.cpp, el entorno de control local y los motores de audio/música/diseño tienen funciones o referencias recientes; se conservaron.

Se identificaron dos posibles retiros sin procesos activos: TabbyAPI/ExLlamaV3 (9.49 GB; la interfaz de Windows lo marca como no disponible y el código solo consulta su estado) y FreeCAD 1.1.4 (2.15 GB; los workers del proyecto apuntan a FreeCAD 26.3.0). La protección del sistema bloqueó el borrado recursivo de ambas carpetas, por lo que **siguen instaladas**. FreeCAD 26.3.0 permanece intacto.

El caché general de `uv` y el registro local de inferencia se conservaron porque no se demostró que fueran prescindibles y pueden contener datos útiles o privados. El modelo local cargado terminó junto con Matick; para seguir usando el chat habrá que volver a cargarlo.

## Pruebas

- Se siguió TDD para la búsqueda: las pruebas nuevas fallaron antes de implementar las rutas y la interfaz, y pasaron después.
- En el checkout de la rama preparada: **15 pruebas Python y 4 pruebas Node pasaron**. Cubren la integración con Nube IA, el fallback local, el WebView, rutas de J.A.R.V.I.S., cámara y geometría GLB.
- La API pública de Nube IA respondió a una consulta de comprobación con tres resultados.
- La cámara física «Web Camera» produjo un JPEG válido de 8,787 bytes desde el módulo local; el flujo se detuvo al terminar.
- La interfaz de escritorio no quedó abierta para una prueba visual final. Falta validar el buscador dentro de la ventana y el video MJPEG dentro de J.A.R.V.I.S.; las pruebas automatizadas no sustituyen esas comprobaciones.

## Referencias revisadas

- [Agent S](https://github.com/simular-ai/agent-s)
- [Windows-Use](https://github.com/Jeomon/Windows-Use)
- [LM Studio Bionic](https://lmstudio.ai/blog/introducing-lm-studio-bionic)

**Morlet — Estudiante de Ingeniería Mecatrónica de UPIITA - IPN**
