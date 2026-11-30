# Matick Code v2.0 integrado en Matick Studio LM

Matick Code v2.0 es el ejecutable nativo de consola en español de México (`Matick Code.exe`, en la raíz de `C:\IA\Matick Studio LM`, con acceso directo `matick-code.cmd`). Funciona tanto en modo independiente desde cualquier terminal como integrado dentro de la **Consola de Matick Studio LM** (`Ctrl+\``) y en ventana aparte desde **Configuración → Matick Code**.

## Código fuente y compilación
- Fuente modular: `App\matick_code_cli\src\*.js` (18 módulos, cero dependencias externas npm).
- Recursos embebidos en el ejecutable: `App\matick_code_cli\assets\` y `App\cloud\matick_cloud\matick_code_lib\matickcode\`.
- Compilación nativa con Node 26 SEA (`--build-sea` + `useCodeCache`):
  ```powershell
  & "C:\IA\Matick Studio LM\runtime\node\node.exe" "C:\IA\Matick Studio LM\App\matick_code_cli\build.mjs"
  ```

## Capacidades principales (100% español mexicano)
- Modos de permisos rotables en vivo con `Shift+Tab` o `/modo`: `manual`, `aprobar`, `automatico`, `plan` (solo lectura) y `omitir` (conservando barrera dura contra destrucción del sistema y carpetas de Windows).
- 19 herramientas nativas en español mexicano (`leer_archivo`, `escribir_archivo`, `editar_archivo`, `editar_lote`, `listar_carpeta`, `buscar_archivos`, `buscar_texto`, `ejecutar_consola`, `leer_proceso`, `detener_proceso`, `ejecutar_codigo`, `git_herramienta`, `consultar_web`, `buscar_rag_matick`, `lista_tareas`, `memoria_proyecto`, `usar_habilidad`, `lanzar_subagente`, `preguntar_usuario`) + servidores MCP dinámicos (`stdio` y `HTTP`).
- Motor multi-lenguaje propio con los 8 entornos portables de Matick Studio LM: PowerShell 7.7, CMD, Python 3.15, JavaScript (Node 26), TypeScript, SQL (SQLite), C# (.NET 8) y Java (JDK 21).
- Sesiones persistentes en SQLite (`~/.matick-code/sesiones.sqlite3`) con puntos de control automáticos (`/deshacer`), compactación (`/compactar`), `--continuar`, `--reanudar`, `--bifurcar`, `--trabajo-git`, `--fondo` (`agentes`/`registros`/`adjuntar`/`detener`/`eliminar`), ganchos (`antes_herramienta`, `despues_herramienta`, `al_enviar`, `al_terminar`) y salidas `-p` en `texto`, `json` (con `--esquema-json`) o `flujo-json`.
- Compatibilidad legada: `python -m matick_code` delega automáticamente a `Matick Code.exe` (pasa `--legado-python` para usar el CLI Python anterior).
