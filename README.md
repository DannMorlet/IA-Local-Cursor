# Matick Studio LM

Código fuente curado de Matick Studio LM, actualizado al 2 de diciembre de 2026. Incluye el backend local, interfaz web, Matick Code CLI, integraciones, herramientas y pruebas disponibles en el proyecto.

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

## Actualización de Matick — 2026-12-02

- Vista previa web dentro de la interfaz, con contenido local en un `iframe` aislado, CSP restrictiva y navegación a HTTPS o loopback. La ventana de escritorio activa expone «Vista web» y «Vista previa web» en su árbol accesible.
- Cámara de J.A.R.V.I.S. con OpenCV/DirectShow y FFmpeg de respaldo. La captura real de cámara ya se comprobó desde el módulo; falta reiniciar la instancia abierta para cargar el worker en la ventana de escritorio.
- Windows UI Automation continúa como lectura semántica prioritaria para el control de PC; el análisis visual/OCR queda como respaldo.
- Pruebas de esta actualización: Python 7/7, Node 7/7 y sintaxis Python/JavaScript correcta. Límites de la comprobación y limpieza pendiente: [informe del 2 de diciembre](docs/MATICK-WEBVIEW-CAMARA-PC-2026-12-02.md).

Morlet — Estudiante de Ingeniería Mecatrónica de UPIITA - IPN.
