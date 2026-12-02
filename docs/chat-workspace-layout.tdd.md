# Espacio de Chat y plegado de los chats mini

Fecha: 2 de diciembre de 2026

## Cambio

- El menú de Matick usa el espacio vertical disponible para sus opciones y permite leer los nombres completos de herramientas largas.
- La vista Chat inicia más cerca del encabezado. La vista inicial de Trabajo también reduce el espacio vacío superior.
- Las tarjetas dinámicas de Mini Clare y Mini Leon reciben un botón accesible para plegar o volver a mostrar su conversación.
- Al comenzar un trabajo, ambas conversaciones se pliegan para dejar más espacio a la tarea. El usuario puede abrir una tarjeta durante el trabajo; el estado no vuelve a cerrarse por cambios de la interfaz.
- Los controles conservan las tarjetas visibles, con su nombre y estado, y ocultan solo el selector de modelo, el último mensaje y el campo de escritura.

## TDD y comprobaciones

1. Se escribieron primero cuatro pruebas para el área de navegación, el espacio superior, la carga del recurso y el comportamiento de los controles. Las cuatro fallaron antes de implementar el cambio.
2. Se implementó `mini_chats.mjs`, sus estilos en `navegacion-principal.css`, la carga desde `index.html` y la ruta permitida en `server.py`.
3. Las cuatro pruebas nuevas y las seis de navegación aprobaron: 10/10.
4. `node --check` aprobó `mini_chats.mjs`; `python -m py_compile` aprobó `server.py`.

## Estado de la comprobación en la app

Los archivos también se copiaron a la instalación local `C:\IA\Matick Studio LM\App\cloud\matick_cloud`. En esta revisión el servidor local no respondió en `127.0.0.1:8787`, así que todavía no se confirmó la carga de los recursos en una ventana de Matick ni su acomodo visual después del siguiente arranque.
