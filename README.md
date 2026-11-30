# Matick Studio LM

Código fuente curado de Matick Studio LM, actualizado al 29 de noviembre de 2026. Incluye el backend local, interfaz web, Matick Code CLI, integraciones, herramientas y pruebas disponibles en el proyecto.

## Estructura

- `App/cloud/matick_cloud/`: backend Python y UI web local.
- `App/cloud/matick_code/`: módulos de Matick Code.
- `App/cloud/tests/`: pruebas del backend.
- `App/matick_code_cli/`: CLI modular en JavaScript.
- `App/integrations/`: conectores locales.
- `App/tools/` y `App/docs/`: utilidades y documentación técnica.

## Privacidad y archivos locales

Este repositorio contiene código y documentación técnica. Los modelos, datos de usuario, bases locales, credenciales, runtimes, cachés y binarios del equipo permanecen fuera del repositorio. Copia `.env.example` a `.env` y configura tus valores localmente.

## Estado de auditoría — 2026-11-29

Se corrigieron siete fallos confirmados en PC y en fuente móvil. La suite local pasó 218/218; py_compile pasó en los módulos principales.

La auditoría incluye comprobación física del POCO F6 con Morlet Reloj 2.0.12/2037: APK instalado verificado por hash, historial conservado y una lectura remota de solo lectura hacia Matick en PC completada. Quedan 36 escenarios móviles pendientes; la lista y sus límites están en docs/AUDITORIA-200-FALLOS-2026-11-29.md.