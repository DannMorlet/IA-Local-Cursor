# Matick Studio LM: WebView, cámara y control local de PC

Fecha de revisión: 2 de diciembre de 2026.

## Qué quedó integrado

### Vista previa web dentro de Matick

La interfaz incluye una pestaña «Vista web» con barra de dirección, controles para abrir archivos HTML/CSS/JS locales, ajuste de tamaño y un marco aislado para la vista previa. El controlador se sirve desde `/app/webview-preview.js`.

La navegación acepta sitios HTTPS y direcciones HTTP de loopback. Bloquea protocolos inseguros y HTTP remoto. Las vistas previas HTML locales usan un `iframe` aislado con CSP que bloquea conexiones de red y acceso al origen de Matick; cada archivo local tiene un límite de 2 MB.

Comprobación en la ventana de escritorio viva: Windows UI Automation encontró los botones «Vista previa web» y «Vista web». La lectura no cambió la conversación abierta.

### Cámara de J.A.R.V.I.S.

La cámara `Web Camera` aparece en Windows y el permiso de Matick está encendido. El FFmpeg incluido detectaba el dispositivo, pero no recibía cuadros. Se agregó un worker que usa OpenCV del entorno local ya instalado en Matick y mantiene FFmpeg como respaldo. Conserva el índice original de la cámara seleccionada, redimensiona el JPEG y no guarda cuadros en disco.

Se comprobó desde el módulo real que el worker recibió un cuadro 2560 × 1440 y que el flujo continuo entregó un JPEG válido. La prueba mantuvo el cuadro en memoria y lo liberó al terminar. **El servidor Python de la instancia de escritorio seguía activo antes de este último cambio; debe reiniciarse para cargar el worker y ver el arreglo desde J.A.R.V.I.S.** No se reinició para no interrumpir la sesión abierta.

### Control de la PC

Matick ya cuenta con lectura semántica de ventanas y controles mediante Windows UI Automation, y respaldo visual/OCR para superficies que no exponen controles accesibles. Las acciones deben verificarse leyendo de nuevo el estado de la interfaz. El reconocimiento visual con UI-TARS, ShowUI y OmniParser queda bajo demanda; no hace falta mantenerlos cargados cuando no se usan.

La revisión de [Agent S](https://github.com/simular-ai/agent-s), [Windows-Use](https://github.com/Jeomon/Windows-Use) y [LM Studio Bionic](https://lmstudio.ai/blog/introducing-lm-studio-bionic) sirvió para contrastar el ciclo de percepción–acción–verificación, el uso de controles semánticos y la vista previa aislada. Se documentan patrones; no se copió código de esos proyectos ni se añadió otro motor grande.

Los modelos locales pequeños pueden ganar precisión operativa con herramientas, contexto, pasos y verificaciones. Eso no garantiza que tengan la misma capacidad general que GPT‑6.2 Astra o Claude Code.

## Limpieza revisada

Los registros locales de inferencia muestran uso de los grupos de modelos instalados, así que no se eliminó ningún peso de modelo. UI-TARS, ShowUI, OmniParser, llama.cpp, el entorno de control local y los motores de audio/música/diseño tienen funciones o referencias recientes; se conservaron.

Se identificaron dos posibles retiros sin procesos activos: TabbyAPI/ExLlamaV3 (9.49 GB; la interfaz de Windows lo marca como no disponible y el código solo consulta su estado) y FreeCAD 1.1.4 (2.15 GB; los workers del proyecto apuntan a FreeCAD 26.3.0). La protección del sistema bloqueó el borrado recursivo de ambas carpetas, por lo que **siguen instaladas**. FreeCAD 26.3.0 permanece intacto.

El caché general de `uv` y el registro local de inferencia se conservaron porque no se demostró que fueran prescindibles y pueden contener datos útiles o privados. El modelo local cargado terminó junto con Matick; para seguir usando el chat habrá que volver a cargarlo.

## Pruebas

- Cámara: 4 pruebas Python para diagnóstico, alternativa OpenCV y selección del dispositivo.
- Interfaz: 3 pruebas Python para burbuja de Mini Clare, permisos de cámara y carga de la pestaña WebView.
- Vista previa: 7 pruebas Node para URL segura, CSP, límites de origen y aislamiento del `iframe`.
- Sintaxis Python y JavaScript: correcta.
- UI Automation en la app abierta encontró las etiquetas de la pestaña WebView.
- Cámara física: cuadro fijo y flujo continuo comprobados desde el módulo local; falta comprobar el MJPEG dentro de la app. El cierre normal terminó el backend y el modelo local; el relanzamiento quedó bloqueado por la revisión automática ("blocked by policy"), así que hace falta abrir Matick y validar el flujo.

## Referencias revisadas

- [Agent S](https://github.com/simular-ai/agent-s)
- [Windows-Use](https://github.com/Jeomon/Windows-Use)
- [LM Studio Bionic](https://lmstudio.ai/blog/introducing-lm-studio-bionic)

**Morlet — Estudiante de Ingeniería Mecatrónica de UPIITA - IPN**
