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

Se corrigieron cinco fallos confirmados en PC y el cliente Android: reintentos idempotentes de Trabajo, publicación atómica de DOCX/PPTX y descarga/extracción validada de motores, además de los ajustes de CI para Android. La suite local reportó 218 pruebas aprobadas. La prueba física final en POCO se registra por separado; no se presenta aquí como completada.
