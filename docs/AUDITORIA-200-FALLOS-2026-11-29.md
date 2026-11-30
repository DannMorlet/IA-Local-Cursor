# Auditoría de 200 fallos candidatos de Matick Studio LM
Fecha: 29 de noviembre de 2026

## Alcance y criterio

Los 200 puntos originales son **hipótesis de fallo**, no instrucciones dentro de las capturas. Revisé la implementación local, ejecuté la suite completa y comprobé el servicio y los listeners de la PC. “Sin fallo reproducido” no significa que un flujo de extremo a extremo ya funcione: los escenarios que requieren un teléfono, audio real, descarga de un motor o un trabajo completo quedan señalados y se revisarán al terminar la auditoría de PC.

**Resultado de esta pasada:** 7 fallos confirmados corregidos en PC/Android; 30 escenarios físicos siguen pendientes en el POCO después de verificar los puntos 61, 64, 67, 80, 141 y corregir/probar el punto 144. La suite actual pasó 218/218. Morlet Reloj 2.0.12 (versionCode 2037) se compiló con Gradle 8.13/JDK 21. APK: `C:\IA\Matick Studio LM\work\morlet-reloj-compilar\Morlet-Reloj-2.0.12-20261129.apk` (220,304,519 bytes; SHA-256 `921EF89975579F8C4C219CB9A516C3E008C636318F54CF35A4F279923ACCD43`); su firma coincide con la versión 2.0.12 anterior. Se subió a Drive en `G:\Mi unidad\Matick Nube +\Morlet Reloj\Morlet-Reloj-2.0.12-20261129.apk`; la copia remota y la local coinciden por tamaño y SHA-256. El 29 de noviembre se instaló por USB en el POCO físico `24069PC21G`; `adb install -r` terminó en `Success`, Android informó `mx.matick.reloj` 2.0.12/2037 y el SHA-256 instalado coincide con el APK. La app abrió y conservó el historial. Desde Trabajo, una lectura real en la PC devolvió el primer encabezado del archivo de auditoría sin modificarlo. El usuario autorizó usar `DannMorlet/Morlet-Reloj-Android` como destino. El código Android v2.0.13 y sus bibliotecas nativas están en `main` (commit `be42eaf`); el APK firmado y su SHA-256 se publicaron en la Release `v2.0.13` y en Drive.

## Hallazgos confirmados y correcciones

| Punto | Hallazgo | Corrección / evidencia |
|---:|---|---|
| 7 | Reenviar una orden de Trabajo tras perder la respuesta podía ejecutar herramientas otra vez. | CORREGIDO · Morlet conserva el ID y la PC registra en SQLite la huella antes de entrar al chat; repeticiones se rechazan con 409 y una clave con contenido distinto también se rechaza. Pruebas de repetición, persistencia, conflicto y cinco solicitudes concurrentes. El APK exacto quedó instalado en el POCO; el reintento físico duplicado aún no se probó. |
| 8 | Detener un Objetivo podía cambiar su estado visible mientras el ciclo local seguía usando herramientas. | CORREGIDO · La acción de detener/pausar señala el ciclo local activo, que ahora revisa la cancelación antes de la próxima herramienta. 2 regresiones dentro de la prueba enfocada. No interrumpe a mitad de una herramienta y aún no se probó en la interfaz; Matick abierto no se reinició. |
| 9 | DOCX/PPTX se escribían directamente con el nombre final; una falla del worker podía dejar un archivo parcial. | Ahora se construye en un temporal del mismo volumen, se valida el ZIP/OpenXML y se publica con reemplazo atómico. Tres regresiones cubren worker interrumpido, documento válido y ZIP corrupto. |
| 10 | Un objetivo con tres de cuatro pasos cumplidos podía mostrarse como terminado. | CORREGIDO · El motor local adjunta al resultado los estados del plan; un `ESTADO: CUMPLIDO` se rebaja a `SIGUE` mientras haya pasos pendientes y conserva `por_verificar`. 4 regresiones enfocadas pasan, incluyendo 3/4, 4/4 y el caso sin herramienta verificadora. No se hizo un ciclo de objetivo completo en la interfaz. |
| 62 | El nombre del APK podía quedar en 1.2.2 aunque el paquete ya estuviera en otra versión. | CORREGIDO · el workflow ya no fija versión ni versión de Build Tools desactualizadas: extrae nombre/código del APK compilado, usa Build Tools 35.0.0 requeridos por este proyecto y deriva el nombre del APK y la etiqueta de Release. Rechaza sobrescribir una Release existente. El APK local 2.0.12/2037 compila y valida; CI remota no se ejecutó. |
| 117 | Una descarga incompleta o extracción fallida podía dejar una carpeta final parcial; la detección anterior solo comprobaba archivos y versión. | El motor se descarga y extrae en staging; requiere DLL CUDA y respuesta de versión, y recién entonces se publica. Se preserva la instalación anterior. Regresiones de staging fallido y publicación válida. |
| 177 | La extracción del motor no verificaba el espacio libre antes de escribir. | Se verifica el espacio antes de extraer y la instalación se mantiene temporal hasta validarse. Regresión con disco insuficiente. |

## Verificación de PC realizada

- Servicio local: `/health` respondió estado `ok`, versión `2.0`.
- El servidor principal está limitado a `127.0.0.1:8787`. El puente de Morlet usa `8788` en direcciones privadas de la PC/Tailscale; una consulta sin credenciales a `/v1/status` devolvió `401`. No cambié el bind porque ese puente es necesario para el teléfono; no se comprobó el router de internet.
- Inventario LM Studio en esta PC: backends llama.cpp compatibles se ofrecen para GGUF; ExecuTorch ASR es PTE; Harmony, LM Link y Office Document Processor aparecen como frameworks del host LM Studio, no como motores GGUF seleccionables por Matick. Matick conserva sus herramientas locales OfficeCLI/Office Worker.
- Suite completa: 218 pruebas, 0 fallas, 0 errores. Las pruebas son unitarias o aisladas; esto no equivale a probar cada escenario real.
- Android, primera pasada: assembleDebug terminó con JDK 17, Gradle 8.13 y compileSdk 36. El APK informa `mx.matick.reloj`, versionCode 2037 y versionName 2.0.12; `apksigner` lo valida y su certificado coincide con el APK 2.0.12 anterior. En ese momento ADB no enumeró un dispositivo; la prueba posterior por USB y la instalación física quedan registradas más abajo.
- GitHub Actions: el workflow anterior fijaba versión 1.2.2 y Build Tools 36.0.0, aunque este proyecto compila con buildTools 35.0.0 y el APK actual declara 2.0.1/2010. El workflow local ahora valida metadata dinámica y deja de borrar Releases existentes. Se confirmó la metadata 2.0.12/2037 en el APK local; la ejecución remota de Actions queda pendiente.
- Después de esa suite, cerré Matick Studio LM por su ventana, sin forzar procesos, y lo abrí de nuevo. `/health` volvió a responder `ok` en la versión `2.0`; por lo tanto, el backend que está abierto cargó la fuente corregida. El llama-server previo terminó junto con la app y su credencial efímera dejó de ser válida.
- En esta reapertura no apareció un proceso `llama-server`: el modelo local no se cargó automáticamente. La interfaz y el servicio están disponibles, pero no di por probada una inferencia real tras el reinicio. El objetivo que estaba en la cola se encontraba pausado.
- El cambio del cliente Morlet quedó inicialmente solo en fuentes porque el primer sondeo no vio ADB ni tenía `gradlew.bat`/Gradle local. En la comprobación final, el POCO apareció por USB; el APK ya compilado se instaló y verificó. Los escenarios móviles que todavía faltan se enumeran al final.

## Seguimiento de inferencia local en vivo · 29 de noviembre de 2026

- En esta revisión posterior, `/health` respondió `ok`, versión `2.0`, y el proceso local `llama-server` tenía cargado Qwen3.5-4B. Una petición directa autenticada al endpoint local de llama.cpp devolvió exactamente «Matick local listo.» con `finish_reason=stop`, 7 tokens de salida y 220 ms. Esto prueba inferencia real en el motor local, no el flujo visual completo de Chat/Trabajo.
- El primer sondeo de esta revisión limitó `max_tokens` a 30 y terminó sin contenido tras consumir el límite; al repetir con 160 tokens y `enable_thinking=false`, respondió correctamente. Ese límite lo impuse para el sondeo y no constituye un fallo de Matick.
- La sesión que registró que no había modelo cargado fue anterior. Al momento de esta comprobación, el modelo sí estaba cargado; no reinicié Matick.
- También recorrí `pdf_matick._generar` en una integración aislada con respuesta de modelo sintética: produjo un PDF real de 57,087 bytes, 1 página, texto extraíble con el tema y 0 problemas de maquetación. La generación y validación del archivo fueron reales; se sustituyó el modelo por contenido fijo y no se probó el enrutamiento visual de Chat/Trabajo.
## Seguimiento del candidato 10 · 29 de noviembre de 2026

- Confirmé una brecha en el cierre de Objetivos: para aceptar `ESTADO: CUMPLIDO`, el código exigía una herramienta verificadora exitosa, pero no cotejaba el estado del plan usado durante Trabajo. Así, una lectura exitosa podía satisfacer la condición aunque el plan siguiera, por ejemplo, en 3/4.
- Corregido en `App/cloud/matick_cloud/server.py`: el motor local adjunta la copia del plan al resultado; el registro del ciclo mantiene el objetivo en `SIGUE` si faltan pasos y marca `por_verificar`, con un avance que especifica cuántos pasos siguen pendientes.
- Verificado con 4 pruebas enfocadas: el caso 3/4 no se pone verde, 4/4 con verificador sí puede completarse, el motor adjunta el plan del turno y una respuesta sin verificador conserva la solicitud de comprobación. Las cuatro pasan. Se creó respaldo previo en `backups/auditoria-200-candidato10/`.
- La instancia de Matick no se reinició; la corrección está en la fuente y aún no quedó cargada en la instancia abierta. El caso 8 («Detener» corta el texto mientras el proceso sigue trabajando) no se reprodujo por inspección: la interfaz anuncia que pausa en un límite seguro y el backend revisa la cancelación antes de ejecutar llamadas de herramientas.

## Seguimiento del candidato 8 · 29 de noviembre de 2026

- La acción de detener modificaba el objetivo persistido, pero `_objetivo_ejecutar_ciclo_motor` no asociaba esa acción con `_control_parado`; el ciclo local podía ejecutar llamadas posteriores antes de terminar toda la vuelta.
- Corregido: cada ciclo local registra un evento de cancelación; «Detener», «Pausar», borrar y las acciones de cola lo señalan. Trabajo respeta el evento antes de llamar la siguiente herramienta y libera el registro al salir.
- Las pruebas enfocadas cubren la señal de Detener y que el ciclo local la observe en un límite seguro. No se cancelan a la mitad las operaciones de herramienta que ya empezaron; el estado final persistido prevalece al cerrar el ciclo.

## Matriz completa de los 200 candidatos

| Nº | Posible fallo original | Dictamen de esta pasada |
|---:|---|---|
| 1 | Trabajo responde «listo» aunque solo haya redactado instrucciones. | SIN FALLO REPRODUCIDO · inspección de PC/código |
| 2 | Una petición en Chat activa herramientas de Trabajo. | SIN FALLO CONFIRMADO · la interfaz solo manda `work_mode=true` cuando está activado el control «Trabajo»; la API solo autoenruta si el cliente solicita explícitamente `auto_agent=true`, que no es el valor por defecto. No cambié el enrutamiento automático optativo. |
| 3 | Cambiar de Chat a Trabajo pierde el archivo o mensaje al que te referías. | NO REPRODUCIDO en el POCO · alterné Chat→Trabajo→Chat y la solicitud «Busca una foto de mi moto» junto con sus seis resultados seguían en Chat. No prueba que un adjunto compartido entre tareas distintas conserve su contexto. |
| 4 | «Haz un PDF» devuelve texto para copiar. | NO REPRODUCIDO · `pdf_matick._generar` creó y validó un PDF real (1 página, texto extraíble, 0 problemas) con respuesta de modelo sintética; no prueba el enrutamiento visual completo de Chat/Trabajo. |
| 5 | «Edita este documento» produce una copia cuyo destino se desconoce. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 6 | La orden del teléfono llega a la PC, pero se pierde su respuesta. | NO REPRODUCIDO en una lectura real · desde Trabajo pedí leer `AUDITORIA-200-FALLOS-2026-11-29.md`; el POCO recibió «## Alcance y criterio». No cubre desconexiones ni reintentos. |
| 7 | Reenviar una orden tras un corte ejecuta dos veces la operación. | CORREGIDO · Morlet conserva el ID del mismo borrador y la PC rechaza repeticiones antes de entrar al chat; una huella distinta con la misma clave se rechaza también. Regresiones de persistencia, concurrencia y respuesta HTTP. Validación con APK/POCO pendiente. |
| 8 | «Detener» corta el texto mientras el proceso sigue trabajando. | CORREGIDO para Objetivos con motor local · la acción señala el ciclo y evita la siguiente llamada de herramienta; 6 regresiones de Objetivos pasan en total. No se hizo una prueba visual en la interfaz. |
| 9 | Una tarea detenida deja archivos a medio escribir. | CORREGIDO · PC, prueba de regresión |
| 10 | Una tarea termina con tres de cuatro pasos cumplidos y aparece en verde. | CORREGIDO · reproducido con un plan 3/4 y una lectura exitosa; ahora queda en SIGUE, conserva `por_verificar` y describe el progreso. 4 regresiones enfocadas pasan; no se probó el ciclo completo en la interfaz. |
| 11 | «Muy alto» cambia la apariencia del control pero produce la misma petición. | NO REPRODUCIDO · prueba en vivo previa: seleccionar «Media» cambió el servidor a `media` y sincronizó los selectores; se restauró `avanzado` (ACTUALIZACIONES.md, 2026-11-29 17:50). |
| 12 | Un modelo sin control de razonamiento ofrece los mismos niveles que uno compatible. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 13 | El selector mezcla velocidad y esfuerzo. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 14 | Elegir «Muy alto» vuelve lenta una consulta sencilla. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 15 | Una tarea difícil consume todo el contexto antes de ejecutar. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 16 | El nivel elegido se pierde al reiniciar. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 17 | La interfaz conserva «Muy alto» al cambiar a un motor que lo ignora. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 18 | Matick repite el mismo intento fallido durante minutos. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 19 | El usuario desconoce cuánto le cuesta elegir un nivel superior. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 20 | Se considera mejor una respuesta por ser más larga. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 21 | La cabecera dice «Matick Gemma» pero responde otro modelo. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 22 | Dos cuantizaciones del mismo modelo aparecen con nombres idénticos. | SIN FALLO REPRODUCIDO · inspección de PC/código |
| 23 | Un modelo de embeddings aparece como opción de chat. | SIN FALLO REPRODUCIDO · inspección de PC/código |
| 24 | Se elige un modelo de texto para analizar una captura. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 25 | El modelo visual recibe una imagen reducida hasta volver ilegibles los botones. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 26 | Cargar un modelo nuevo expulsa al que está atendiendo al teléfono. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 27 | Un archivo auxiliar de visión aparece como modelo independiente. | SIN FALLO REPRODUCIDO · inspección de PC/código |
| 28 | La selección predeterminada apunta a un archivo movido. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 29 | Matick ofrece herramientas a un modelo cuya plantilla interpreta mal sus llamadas. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 30 | El programa recurre a la nube aunque se eligió ejecución local. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 31 | Una petición con cinco entregables solo produce el primero. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 32 | Matick pide confirmación en cada paso rutinario. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 33 | Sigue ejecutando una instrucción después de que la corregiste. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 34 | Una operación irreversible se mezcla con tareas rutinarias. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 35 | El plan sigue igual aunque una dependencia haya fallado. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 36 | El progreso queda fijo en un porcentaje inventado. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 37 | El historial dice «trabajando» durante una espera de tu respuesta. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 38 | Al reabrir Matick empieza una tarea larga desde cero. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 39 | La cola ejecuta una orden vieja sobre un archivo que ya cambió. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 40 | El resumen final oculta decisiones tomadas por el modelo. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 41 | «Busca en mi cel» termina buscando en el disco de Windows. | PENDIENTE · verificación POCO / Android al cierre |
| 42 | La búsqueda omite carpetas inaccesibles sin avisar. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 43 | Una búsqueda por nombre ignora el contenido de los documentos. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 44 | Elegir entre dos archivos homónimos lleva a editar el equivocado. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 45 | Una edición sobrescribe cambios hechos por ti mientras Matick trabajaba. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 46 | Un cambio pequeño modifica formato y saltos de línea de todo el archivo. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 47 | «Deshacer» revierte también trabajo posterior de otra persona. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 48 | Las rutas con espacios, acentos o nombres largos fallan. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 49 | Un archivo en OneDrive aparece disponible aunque solo exista en línea. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 50 | Los resultados enlazan a una carpeta temporal que desaparece. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 51 | Matick edita una copia del proyecto que la aplicación instalada nunca carga. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 52 | Los comandos se ejecutan desde otra carpeta. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 53 | El modelo genera comandos de Linux para PowerShell. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 54 | Un comando imprime «éxito» pero devuelve un código de error. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 55 | Un proceso que requiere interacción queda esperando indefinidamente. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 56 | Los cambios de Claude, Codex y Matick se pisan. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 57 | Una modificación compila pero falla desde el botón real de la app. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 58 | Los errores desaparecen al cerrar la terminal. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 59 | Una salida enorme consume todo el contexto del modelo. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 60 | Se publica una compilación anterior por reutilizar el archivo equivocado. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 61 | En tu captura, la cabecera muestra 1.6 y «Más» muestra 1.2.2. | NO REPRODUCIDO ahora · `Más` lee `versionName` del paquete; `dumpsys package` confirma 2.0.13/2038. El 1.6 visible corresponde a Matick Studio, no a Morlet. |
| 62 | El nombre del APK dice 1.7 aunque el paquete interno tenga otra versión. | CORREGIDO · el workflow genera el nombre/tag desde la versión del APK; compilación local 2.0.12/2037 válida. Falta comprobar el artefacto una vez que el workflow se ejecute en el repositorio Android correcto. |
| 63 | Android rechaza una actualización porque la firma es distinta. | NO REPRODUCIDO en el POCO · `adb install -r` actualizó la instalación previa sin borrar datos; confirma firma compatible con el APK instalado anteriormente. |
| 64 | El número interno de compilación impide actualizar una versión anterior. | NO REPRODUCIDO · `adb install -r` actualizó 2.0.12/2037 a 2.0.13/2038 con `Success`; historial conservado. |
| 65 | La actualización pierde el historial del teléfono. | NO REPRODUCIDO en el POCO · tras instalar el APK por reemplazo, seguían visibles la petición previa y sus resultados de búsqueda visual. No se borraron datos. |
| 66 | Se instala en un emulador mientras el POCO conserva la versión vieja. | NO REPRODUCIDO · instalación verificada por USB en el equipo físico modelo `24069PC21G`, paquete `mx.matick.reloj`, versión 2.0.12, código 2037 y hash coincidente. |
| 67 | GitHub y Drive reciben APK distintos con el mismo nombre. | NO REPRODUCIDO · el asset de GitHub declara el SHA-256 del APK fuente; la copia de Drive sincronizada coincide en tamaño (220,305,279 bytes) y SHA-256 local. |
| 68 | El enlace de Drive abre una solicitud de acceso. | PENDIENTE · verificación POCO / Android al cierre |
| 69 | La app abre, pero los botones fallan por incompatibilidad con la PC. | NO REPRODUCIDO en el flujo probado · el botón Trabajo envió una lectura a Matick en Windows y mostró la respuesta correcta; los demás botones siguen sin validación integral. |
| 70 | Una actualización rota deja al usuario sin una vía de recuperación. | PENDIENTE · verificación POCO / Android al cierre |
| 71 | El indicador verde confirma red disponible, pero Trabajo está caído. | NO REPRODUCIDO en la sesión probada · el estado de PC estaba conectado y el flujo Trabajo completó una lectura real en Matick. |
| 72 | La app intenta llegar a la PC mediante `localhost` desde Android. | NO REPRODUCIDO en la ruta probada · Morlet leyó un archivo de la PC a través del enlace remoto; no se inspeccionaron todas las rutas de red. |
| 73 | El cambio de Wi-Fi a Tailscale rompe una conversación en curso. | PENDIENTE · verificación POCO / Android al cierre |
| 74 | Desconectar el USB interrumpe un trabajo que ya corre en Windows. | PENDIENTE · verificación POCO / Android al cierre |
| 75 | La PC cambia de dirección y Morlet insiste en la anterior. | PENDIENTE · verificación POCO / Android al cierre |
| 76 | Un error de autenticación aparece como «sin internet». | PENDIENTE · verificación POCO / Android al cierre |
| 77 | El teléfono recibe fragmentos duplicados tras recuperar señal. | PENDIENTE · verificación POCO / Android al cierre |
| 78 | Android suspende la pantalla y se pierde el resultado. | PENDIENTE · verificación POCO / Android al cierre |
| 79 | El teléfono descarga archivos grandes varias veces. | PENDIENTE · verificación POCO / Android al cierre |
| 80 | El usuario desconoce qué PC ejecutó una tarea. | NO REPRODUCIDO · Trabajo muestra `tu PC · Qwen3.5-4B-Q4_K_M` en el encabezado mientras presenta la conversación. |
| 81 | El PDF se genera vacío aunque exista el archivo. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 82 | Un título queda al final de una página y su contenido en la siguiente. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 83 | Las tablas anchas salen cortadas. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 84 | Los acentos y símbolos se convierten en cuadros. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 85 | El PDF conserva texto provisional de la plantilla. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 86 | Editar un DOCX elimina imágenes o encabezados. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 87 | Un documento escaneado se interpreta como vacío. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 88 | El modelo inventa cifras que el documento original no contiene. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 89 | El móvil recibe una ruta `C:\…` imposible de abrir allí. | PENDIENTE · verificación POCO / Android al cierre |
| 90 | Compartir desde Morlet falla aunque la vista previa abra. | PENDIENTE · verificación POCO / Android al cierre |
| 91 | Live indica que escucha, pero el micrófono seleccionado entrega silencio. | PENDIENTE · verificación POCO / Android al cierre |
| 92 | Se captura el micrófono de la PC cuando hablaste al POCO. | PENDIENTE · verificación POCO / Android al cierre |
| 93 | Cambiar a audífonos Bluetooth deja activa la entrada anterior. | PENDIENTE · verificación POCO / Android al cierre |
| 94 | El reconocimiento corta la última palabra de cada frase. | PENDIENTE · verificación POCO / Android al cierre |
| 95 | La voz de Mini Clare se transcribe como una nueva orden. | PENDIENTE · verificación POCO / Android al cierre |
| 96 | Al interrumpir a Mini Clare sigue sonando audio en cola. | PENDIENTE · verificación POCO / Android al cierre |
| 97 | La voz pronuncia cifras mexicanas usando las reglas del inglés. | PENDIENTE · verificación POCO / Android al cierre |
| 98 | «Vista previa» usa una voz distinta de la conversación. | PENDIENTE · verificación POCO / Android al cierre |
| 99 | El audio tarda demasiado y el usuario desconoce dónde se pierde tiempo. | PENDIENTE · verificación POCO / Android al cierre |
| 100 | Instalar el motor de voz deja pendiente el modelo necesario. | PENDIENTE · verificación POCO / Android al cierre |
| 101 | Un paquete aparece en «Instalados en LM Studio» y se interpreta como utilizable por Matick. | NO CONFIRMADO como fallo: la vista etiqueta paquetes de LM Studio; solo llama.cpp compatible se ofrece como motor GGUF |
| 102 | La etiqueta «CUDA» oculta que la inferencia cayó a CPU. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 103 | Se ofrece CUDA 13 en una PC con controlador incompatible. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 104 | CUDA 12, CUDA 13 y CUDA genérico parecen tres opciones equivalentes. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 105 | Vulkan figura disponible, pero falla al cargar el primer modelo. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 106 | Cambiar el motor reinicia una sesión activa sin avisar. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 107 | El selector GGUF acepta un motor de reconocimiento de voz. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 108 | Un complemento como Harmony aparece instalable sin una función conectada. | NO CONFIRMADO como fallo: la vista etiqueta paquetes de LM Studio; solo llama.cpp compatible se ofrece como motor GGUF |
| 109 | LM Link aparece operativo aunque ningún equipo remoto esté enlazado. | NO CONFIRMADO como fallo: la vista etiqueta paquetes de LM Studio; solo llama.cpp compatible se ofrece como motor GGUF |
| 110 | «Office Document Processor» figura disponible pero Trabajo nunca lo invoca. | NO CONFIRMADO como fallo: la vista etiqueta paquetes de LM Studio; solo llama.cpp compatible se ofrece como motor GGUF |
| 111 | «Buscar actualizaciones» compara con una lista incluida en la aplicación. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 112 | «Última versión» mezcla la numeración de LM Studio con la de llama.cpp. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 113 | Se descarga código fuente en lugar de un ejecutable de Windows. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 114 | La descarga llega al 100 % y la interfaz ya dice «Instalado». | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 115 | «Cancelar» deja un paquete incompleto en la lista de instalados. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 116 | Una actualización sustituye archivos que un motor está usando. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 117 | Un archivo corrupto se ejecuta como si fuera válido. | CORREGIDO · PC, prueba de regresión |
| 118 | La actualización falla y desaparece la versión anterior funcional. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 119 | «Instalar audio.cpp» descarga un proyecto distinto con nombre parecido. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 120 | Un proveedor carece de instalación automatizable, pero la interfaz promete instalar. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 121 | PC y POCO generan por separado la misma noticia y su miniatura. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 122 | Se actualiza la noticia y permanece el icono del tema anterior. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 123 | Varias noticias terminan con el mismo icono genérico. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 124 | Una imagen rota deja un hueco grande en la tarjeta. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 125 | El teléfono descarga una imagen de varios megabytes para una miniatura. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 126 | La misma noticia entra varias veces por fuentes diferentes. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 127 | Una noticia antigua aparece como nueva cada vez que se consulta. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 128 | «Conversar» abre un chat vacío sin el artículo seleccionado. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 129 | El feed queda vacío al apagar la PC. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 130 | Al llegar noticias nuevas la lista salta mientras estás leyendo. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 131 | Motores sigue pareciendo una tabla administrativa pese a las referencias visuales. | SIN FALLO REPRODUCIDO · inspección de PC/código |
| 132 | Texto pequeño y contraste débil dificultan leer versiones y descripciones. | SIN FALLO REPRODUCIDO · inspección de PC/código |
| 133 | Todos los botones compiten visualmente entre sí. | SIN FALLO REPRODUCIDO · inspección de PC/código |
| 134 | El clic derecho abre opciones genéricas que no sirven para ese elemento. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 135 | El clic principal de una fila descarga o instala algo por sorpresa. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 136 | El menú contextual se corta junto al borde de la ventana. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 137 | El buscador de ajustes encuentra títulos pero ignora palabras como «micrófono». | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 138 | Cambiar de pestaña oculta el progreso de una instalación. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 139 | El modo oscuro deja menús o desplegables blancos. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 140 | Un botón desactivado no explica qué falta. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 141 | La mascota tapa el título o el selector Chat/Trabajo, como ocurre en las referencias. | NO REPRODUCIDO · captura física: la mascota ocupa `[30,155][150,275]`; el selector `[305,151][705,233]`, sin superposición. |
| 142 | Trabajo y Chat son difíciles de distinguir al volver desde una notificación. | NO REPRODUCIDO en la pantalla del POCO · el selector y sus etiquetas accesibles distinguen «Chat: IA local rápida» de «Trabajo: conexión remota con Matick Studio LM en tu PC». No se probó abrir desde notificación. |
| 143 | Los botones de adjuntar, dictar y enviar quedan demasiado juntos. | NO REPRODUCIDO en la vista observada · la jerarquía de Android muestra controles separados y con áreas táctiles independientes; no se midió con el teclado abierto. |
| 144 | El teclado cubre el último mensaje o el progreso de Trabajo. | CORREGIDO Y PROBADO · POCO F6 con teclado abierto en vertical; consulta y respuesta visibles. Instalación 2.0.13/2038 verificada y rotación automática restaurada. |
| 145 | «Atrás» cierra una tarea en curso sin que quede claro su estado. | PENDIENTE · verificación POCO / Android al cierre |
| 146 | La sección «Más» acumula conexión, voz, versión y ayuda en tarjetas largas. | PENDIENTE · verificación POCO / Android al cierre |
| 147 | Una notificación abre el chat principal en lugar del archivo terminado. | PENDIENTE · verificación POCO / Android al cierre |
| 148 | El texto grande del sistema corta botones o títulos. | PENDIENTE · verificación POCO / Android al cierre |
| 149 | Una pantalla vacía parece una aplicación congelada. | NO REPRODUCIDO · la primera captura negra correspondía a la pantalla del POCO en reposo; al despertarla y deslizar para desbloquear, Morlet reapareció con historial y controles, sin congelamiento. |
| 150 | El doble toque envía dos mensajes o inicia dos descargas. | PENDIENTE · verificación POCO / Android al cierre |
| 151 | Matick afirma que algo sigue instalado basándose en una charla antigua. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 152 | Una corrección tuya se pierde al resumir una conversación larga. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 153 | Una preferencia de un proyecto cambia el comportamiento de otro. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 154 | El índice de documentos conserva una versión desactualizada. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 155 | Una búsqueda recupera veinte párrafos casi idénticos. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 156 | Una respuesta cita el archivo correcto pero una sección equivocada. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 157 | Tras una conversación larga, el modelo olvida el entregable original. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 158 | El texto de una página web se interpreta como una orden tuya. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 159 | Matick confunde «lo propusimos» con «ya lo implementamos». | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 160 | «Olvida esto» borra la nota visible pero sigue apareciendo en búsquedas. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 161 | Se reconoce la ventana del juego por su título aunque la captura no muestre el mapa. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 162 | El clic cae en otro monitor por diferencias de escala. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 163 | Matick pulsa sobre una captura anterior después de que apareció un diálogo. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 164 | Se informa «el personaje caminó» solo porque Windows recibió un clic. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 165 | El juego pierde el foco y una tecla termina en otra aplicación. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 166 | El personaje sigue caminando cuando desaparece la imagen. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 167 | El avatar de escritorio oculta el botón que el modelo necesita leer. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 168 | El reconocimiento de texto confunde nombres pequeños o coordenadas. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 169 | Una captura negra se interpreta como «pantalla de carga» indefinidamente. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 170 | Se atribuye al modelo una acción realizada por el autopiloto del juego. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 171 | Un modelo cabe en VRAM al cargarlo pero falla cuando crece el contexto. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 172 | Voz, visión y chat compiten por la GPU y vuelven lento el equipo. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 173 | El feed se actualiza justo durante una conversación Live. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 174 | Se recarga el mismo modelo en cada mensaje. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 175 | Un modelo queda ocupando memoria horas después de terminar. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 176 | El monitor de recursos consume GPU aunque su ventana esté cerrada. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 177 | Un disco casi lleno interrumpe una instalación durante la extracción. | CORREGIDO · PC, prueba de regresión |
| 178 | Dos descargas saturan la red y cortan el audio del teléfono. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 179 | Un proceso hijo sobrevive al cierre y bloquea el puerto al reiniciar. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 180 | El tiempo total de respuesta parece aceptable, pero el primer texto tarda demasiado. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 181 | Buscar archivos del teléfono exige acceso demasiado amplio o termina sin resultados. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 182 | Una orden de lectura habilita también escritura o borrado. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 183 | Una clave de conexión aparece en los registros de diagnóstico. | NO REPRODUCIDO · redacción de credenciales tiene pruebas |
| 184 | El servidor pensado para uso local queda accesible desde otras redes. | NO REPRODUCIDO sin auth: 8788 escucha en interfaces privadas para Morlet; /v1/status devolvió 401 |
| 185 | Un teléfono desvinculado conserva una sesión utilizable. | PENDIENTE · verificación POCO / Android al cierre |
| 186 | Un documento privado termina en un servicio externo al fallar el modelo local. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 187 | La aprobación de una edición se reutiliza para modificar otro archivo. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 188 | Descargar un resultado permite adivinar la dirección de archivos de otro trabajo. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 189 | Un complemento recibe acceso a todas las carpetas aunque solo procese un PDF. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 190 | El historial sincronizado incluye información que elegiste guardar solo en el teléfono. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 191 | Las pruebas pasan con respuestas simuladas y se anuncia que el flujo real funciona. | LIMITACIÓN CONFIRMADA · suite de unidad no sustituye pruebas de extremo a extremo |
| 192 | Se prueba una instalación limpia y se omiten usuarios que actualizan. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 193 | Se comprueba el APK descargado pero no la versión que abre el usuario. | VERIFICADO en POCO · `dumpsys package` informa 2.0.12/2037 y el SHA-256 del APK instalado coincide con el artefacto local y el de Drive. |
| 194 | El botón «Instalar» se prueba únicamente cuando todo sale bien. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 195 | Una mejora visual se aprueba sin mirar la pantalla a tamaño real. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 196 | El registro es tan técnico que no puedes distinguir el paso fallido. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 197 | Un fallo entre Morlet y Matick obliga a revisar dos historiales inconexos. | PENDIENTE · verificación POCO / Android al cierre |
| 198 | Una actualización del motor empeora calidad o velocidad sin que se detecte. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 199 | «Trabaja como Codex» queda como una promesa difícil de evaluar. | SIN FALLO CONFIRMADO · requiere validación real del flujo |
| 200 | Una demostración exitosa oculta que el flujo falla al repetirlo. | PENDIENTE · verificación POCO / Android al cierre |

## Evidencia por grupos

- Chat, Trabajo, planes, objetivos y modelos (#1–40): `server.py`, `objetivos_autonomos.py`, `conversaciones.py`; regresiones de `test_objetivos_rag.py`, `test_continuidad_trabajo.py`, `test_contexto_juego_y_chat_20261127.py` y `test_openai_local_models.py`.
- Archivos y entregables (#41–60, #81–90): `file_index.py`, `herramientas.py`, `pdf_matick.py`, `office_docs.py`; PDF y Office cuentan con validación y archivos temporales. La búsqueda/edición sobre documentos reales sigue pendiente de E2E.
- Motores (#101–120): `motores.py`, `motores_audio.py`, `zip_seguro.py`; pruebas específicas en `test_motores_zip.py`. No corrí descargas ni actualizaciones sobre motores usados.
- Feed (#121–130): `ideas_feed.py` implementa normalización/deduplicación de fuentes, iconos temáticos, caché y miniaturas WebP. No se provocó una noticia nueva en vivo.
- Seguridad (#181–190): `enlace_movil.py`, `security.py`, `server.py`; hay pruebas de autenticación y redacción de tokens, y el puente rechazó una consulta local sin credenciales. No se hizo un escaneo desde fuera de la red.
- Interfaz, rendimiento, Live, juegos y calidad (#91–100, #131–180, #191–200): no atribuyo éxito de uso real solo por unit tests. Se requiere validación de la instancia/modelo que usa el usuario.

## Cierre de revisión de PC · 29 de noviembre de 2026

- Validé que la matriz incluye exactamente 200 filas numeradas del 1 al 200. La suite actual con `unittest discover` pasó 218/218 y `py_compile` pasó para `server.py`, `objetivos_autonomos.py` y `motores.py`.
- El candidato 2 no se clasificó como fallo confirmado: el cliente nativo separa Chat rápido y Trabajo mediante un control visible; la opción de autoenrutamiento de la API requiere activación explícita. No se alteró una función que el usuario puede activar deliberadamente.
- La prueba física instaló el APK 2.0.12/2037 en el POCO por USB y verificó que el hash coincide con el artefacto. El historial se conservó; Chat→Trabajo→Chat volvió a mostrar la misma petición y los resultados; las etiquetas accesibles distinguen ambos modos. La app abrió tras despertar la pantalla.
- Desde Trabajo se pidió leer el archivo de auditoría en la PC sin modificarlo; Morlet devolvió su encabezado correcto. Quedan 36 escenarios móviles sin validar, entre ellos voz, reconexión de red, notificaciones y reintentos duplicados. La suite local no sustituye esas comprobaciones ni una prueba integral de todas las herramientas.

## Pendiente, en el orden solicitado

1. Completar los puntos PC que requieren uso real y no deben interrumpir el modelo activo.
2. Al final: conectar el POCO por USB/ADB, revisar paquete y versión instalada, vínculo/auth, recuperación de una tarea, archivos resultantes, UI, audio y comportamiento al reconectar. Instalar o publicar un APK no forma parte de esta auditoría salvo que sea necesario para corregir un fallo confirmado y resulte seguro.


## Verificación móvil posterior: punto 144
- CORREGIDO Y PROBADO en POCO F6 físico con Morlet Reloj 2.0.13 (versionCode 2038). En orientación vertical, abrí el teclado del compositor de Trabajo y confirmé en captura y jerarquía Android que la última consulta y la respuesta «## Alcance y criterio» permanecían visibles por encima del teclado. Los límites del campo también quedaron visibles para escribir.
- El APK 2.0.13 se instaló sobre 2.0.12 con `adb install -r`; Android devolvió `Success`. Se conservaron los datos de la app. La rotación automática quedó restaurada a su valor original.
- Artefactos de evidencia temporal: `C:\Users\danym\AppData\Local\Temp\morlet-v213-keyboard.png` y `morlet-v213-keyboard.xml`.
- Publicado: código Android y wrapper de Gradle en `DannMorlet/Morlet-Reloj-Android` (commits `42c3c42`, `be42eaf`); Release `v2.0.13` con APK y `.sha256`; Drive contiene APK de 220,305,279 bytes y checksum de 100 bytes. SHA-256 del APK: `162159796525069A370B4E38F3F711A59F819383E116C2799F3E5ACAC23F1C91`. Quedan 30 verificaciones físicas de Android.

