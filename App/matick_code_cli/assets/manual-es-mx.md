# Manual de Matick Code v2.0 (Español de México)

Matick Code es el ejecutable nativo de consola (`Matick Code.exe`) de **Matick Studio LM**. Funciona de forma autónoma desde cualquier terminal de Windows o integrado dentro de la consola de Matick Studio LM (`Ctrl+acento grave`).

## Modos de permisos (`Shift+Tab` o `/modo`)
- **manual**: pide confirmación antes de escribir archivos o ejecutar consola/código.
- **aprobar**: aprueba ediciones dentro del proyecto; pide confirmación para consola/código/MCP.
- **automatico**: aprueba acciones seguras de desarrollo local; pregunta en comandos riesgosos o fuera del proyecto.
- **plan**: solo lectura. Explora el repositorio y presenta un plan antes de tocar nada.
- **omitir**: ejecuta sin confirmaciones interactivas (siempre conserva la barrera dura contra comandos destructivos de Windows y carpetas protegidas).

## Herramientas integradas (19 + MCP)
- Archivos: `leer_archivo`, `escribir_archivo`, `editar_archivo`, `editar_lote`, `listar_carpeta`, `buscar_archivos`, `buscar_texto`.
- Ejecución: `ejecutar_consola` (PowerShell 7.7 con segundo plano), `leer_proceso`, `detener_proceso`, `ejecutar_codigo` (8 lenguajes: Python 3.15, JavaScript, TypeScript, SQL, C# .NET 8, Java 21, PowerShell 7.7, CMD).
- Proyecto y ecosistema: `git_herramienta`, `consultar_web`, `buscar_rag_matick`, `lista_tareas`, `memoria_proyecto`, `usar_habilidad`, `lanzar_subagente`, `preguntar_usuario`.
- Servidores MCP dinámicos (`mcp__<servidor>__<herramienta>`) desde `MCP\config\mcp.json`, `.matick\mcp.json`, `~/.matick-code/mcp.json` o `--mcp`.

## Ejemplos rápidos
- Sesión interactiva: `matick-code`
- Un solo turno en script: `matick-code -p "Revisa los errores de sintaxis en src/" --modo automatico`
- Salida estructurada JSON: `matick-code -p "Resume el proyecto" --formato-salida json`
- Streaming de eventos NDJSON: `matick-code -p "Analiza el repo" --formato-salida flujo-json`
- Sesión en segundo plano: `matick-code --fondo -n "auditoria" "Audita pruebas del proyecto"`
- Reanudar última sesión del proyecto: `matick-code -c`
- Motor multi-lenguaje directo: `matick-code ejecutar python "print(2+2)"`
- Diagnóstico completo: `matick-code diagnostico`
