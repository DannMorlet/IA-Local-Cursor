# Matick Studio LM: WebView, cámara y control local de PC

Fecha de revisión: 2 de diciembre de 2026.

## Qué quedó integrado

### Vista previa web dentro de Matick

La interfaz incluye una pestaña «Vista web» con barra de dirección, controles para abrir archivos HTML/CSS/JS locales, ajuste de tamaño y un marco aislado para la vista previa. El controlador se sirve desde `/app/webview-preview.js`.

La navegación acepta sitios HTTPS y direcciones HTTP de loopback. Bloquea protocolos inseguros y HTTP remoto. Las vistas previas HTML locales usan un `iframe` aislado con CSP que bloquea conexiones de red y acceso al origen de Matick; cada archivo local tiene un límite de 2 MB.

La vista ahora también incluye el buscador de Nube IA. Matick consulta su API de búsqueda y muestra hasta tres fuentes con un botón «Ver aquí» para abrirlas en el mismo visor. Si Nube IA no responde o no devuelve fuentes, Matick intenta su buscador local multifuente. Las consultas se validan (máximo 300 caracteres), las URL se filtran y los títulos y resúmenes se insertan como texto seguro. La consulta se envía al servicio público de Nube IA; la base se puede configurar con `MATICK_NUBE_BASE`.

Comprobación en la ventana de escritorio viva: Windows UI Automation encontró los botones «Vista previa web» y «Vista web». La lectura no cambió la conversación abierta.

Comprobación del servicio local: `GET /v1/web/nube/buscar` devolvió tres fuentes para una consulta pública de prueba. Esto valida la ruta de búsqueda de Nube IA desde el servidor de Matick; aún no equivale a una comprobación visual de los resultados dentro de la pestaña integrada.

### Cámara de J.A.R.V.I.S.

La cámara `Web Camera` aparece en Windows y el permiso de Matick está encendido. El FFmpeg incluido detectaba el dispositivo, pero no recibía cuadros. Se agregó un worker que usa OpenCV del entorno local ya instalado en Matick y mantiene FFmpeg como respaldo. Conserva el índice original de la cámara seleccionada, redimensiona el JPEG y no guarda cuadros en disco.

En la revisión en vivo, `/v1/camara` informó permiso activo, cámara física «Web Camera» detectada y flujo activo. Una lectura acotada de `/app/camara/vivo?tipo=webcam` respondió HTTP 200 como MJPEG e incluyó un cuadro JPEG válido de 8,787 bytes. El cuadro permaneció en memoria durante la comprobación y no se escribió a disco. Falta confirmar visualmente que el elemento `#ar-video` lo presente dentro de la ventana J.A.R.V.I.S.; el backend y el flujo sí respondieron.

### Control de la PC

Matick ya cuenta con lectura semántica de ventanas y controles mediante Windows UI Automation, y respaldo visual/OCR para superficies que no exponen controles accesibles. Las acciones deben verificarse leyendo de nuevo el estado de la interfaz. El reconocimiento visual con UI-TARS, ShowUI y OmniParser queda bajo demanda; no hace falta mantenerlos cargados cuando no se usan. En el servicio vivo, `GET /v1/escritorio` informó `activo=true` y `aislado=false`. Esta revisión no hizo clics ni escribió en otras aplicaciones, así que confirma el estado de configuración, no una acción de escritorio de extremo a extremo.

La revisión de [Agent S](https://github.com/simular-ai/agent-s), [Windows-Use](https://github.com/Jeomon/Windows-Use) y [LM Studio Bionic](https://lmstudio.ai/blog/introducing-lm-studio-bionic) sirvió para contrastar el ciclo de percepción–acción–verificación, el uso de controles semánticos y la vista previa aislada. Se documentan patrones; no se copió código de esos proyectos ni se añadió otro motor grande.

Los modelos locales pequeños pueden ganar precisión operativa con herramientas, contexto, pasos y verificaciones. Eso no garantiza que tengan la misma capacidad general que GPT‑6.2 Astra o Claude Code.

## Limpieza revisada

Los registros locales de inferencia muestran uso de los grupos de modelos instalados, así que no se eliminó ningún peso de modelo. UI-TARS, ShowUI, OmniParser, llama.cpp, el entorno de control local y los motores de audio/música/diseño tienen funciones o referencias recientes; se conservaron.

Se identificaron dos posibles retiros sin procesos activos: TabbyAPI/ExLlamaV3 (9.49 GB; la interfaz de Windows lo marca como no disponible y el código solo consulta su estado) y FreeCAD 1.1.4 (2.15 GB; los workers del proyecto apuntan a FreeCAD 26.3.0). La protección del sistema bloqueó el borrado recursivo de ambas carpetas, por lo que **siguen instaladas**. FreeCAD 26.3.0 permanece intacto.

El caché general de `uv` y el registro local de inferencia se conservaron porque no se demostró que fueran prescindibles y pueden contener datos útiles o privados. El modelo local cargado terminó junto con Matick; para seguir usando el chat habrá que volver a cargarlo.

## Pruebas

- Se siguió TDD para la búsqueda: las pruebas nuevas fallaron antes de implementar las rutas y la interfaz, y pasaron después.
- En el checkout de la rama preparada: **15 pruebas Python y 4 pruebas Node** pasaron para WebView, Nube IA, cámara, rutas de J.A.R.V.I.S. y geometría GLB. El acomodo de Chat/Trabajo y plegado de Mini Clare/Mini Leon pasó **12/12 pruebas de layout** y **18/18** al incluir la navegación; `node --check`, `python -m py_compile` y `git diff --check` también pasaron.
- La ventana local de Matick cargó Chat/Trabajo, ambas tarjetas de Mini Clare/Leon y el panel lateral. El HTML servido incluye el módulo de plegado y el CSS; la prueba de comportamiento cubre minimizar, desplegar y plegar automáticamente al comenzar Trabajo. Aún falta una comprobación visual manual de esos botones dentro de la ventana.
- La consulta de prueba a la búsqueda integrada devolvió tres fuentes desde el servicio local. Falta comprobar visualmente la interacción de «Ver aquí» dentro de la pestaña WebView.
- La ruta local de video de J.A.R.V.I.S. devolvió MJPEG con un cuadro JPEG válido (8,787 bytes), sin guardar la imagen. Falta la confirmación visual final en el HUD.
- Escritorio Local aparece activo y no aislado, pero no se ejecutó una acción real sobre una aplicación. El flujo de UI Automation/OCR requiere una comprobación independiente y acotada antes de darlo por validado.

## Referencias revisadas

- [Agent S](https://github.com/simular-ai/agent-s)
- [Windows-Use](https://github.com/Jeomon/Windows-Use)
- [LM Studio Bionic](https://lmstudio.ai/blog/introducing-lm-studio-bionic)

**Morlet — Estudiante de Ingeniería Mecatrónica de UPIITA - IPN**

### Ajuste final del cuadro de escritura (2 de diciembre)

El selector inicial apuntaba a `#view-home`, pero la vista real usa `#view-workspace`; se corrigió el destino y se centraron juntos el área de Trabajo, el cuadro de escritura y la conversación. En ventanas medianas, el panel derecho usa una columna propia cuando se abre, de modo que deja libre el centro para escribir. Las barras de herramientas pueden bajar de fila, conservar espacio entre botones y dejar aire entre las tarjetas mini y el editor.

La regresión para abrir el panel en ventana mediana falló antes del ajuste (11 pruebas correctas y 1 fallida por faltar la columna); después pasaron las 12 pruebas de layout y las 18 al sumar navegación. Se copió el CSS a `C:\IA\Matick Studio LM` y se actualizó el sello a `202612027`. El servidor respondió HTTP 200 en `/health`, `/app` y en el CSS nuevo. Después de recargar Matick, la captura nativa mostró el cuadro y las tarjetas Mini Clare/Mini Leon completos, sin recortes ni cruces visibles.
