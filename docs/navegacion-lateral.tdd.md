# Evidencia TDD: navegación lateral

Fecha: 2 de diciembre de 2026.

## Recorridos cubiertos

1. Chat y Trabajo son los únicos modos principales y aparecen juntos en la barra izquierda.
2. API, Nube IA y Vista web aparecen como accesos laterales, sin duplicarlos en la barra superior.
3. La app de escritorio puede descargar el CSS de navegación mediante su lista explícita de recursos locales.

## RED

El punto de control `04d7b1e` agregó una prueba para la ruta de recursos. En la instalación local, la suite registró **5 aprobadas y 1 fallida**: `server.py` no publicaba `navegacion-principal.css`, por lo que el servidor respondía 404 aunque el archivo existía.

Comando usado en PowerShell:

```powershell
$env:MATICK_WEB_ASSET_DIR = 'C:\IA\Matick Studio LM\App\cloud\matick_cloud\web'
$env:MATICK_SERVER_PY = 'C:\IA\Matick Studio LM\App\cloud\matick_cloud\server.py'
node --test App\cloud\matick_cloud\tests\test_navigation_sidebar.test.cjs
```

## GREEN

- Se agregó `/app/navegacion-principal.css` a `web_routes` en `App/cloud/matick_cloud/server.py` y a la instalación activa.
- La misma suite terminó con **6/6 aprobadas**.
- `python -m py_compile` pasó en el servidor de la rama y en el servidor instalado.
- Después de abrir Matick con el servidor actualizado, el endpoint `http://127.0.0.1:8787/app/navegacion-principal.css?v=20261202-2` respondió **HTTP 200**, tipo `text/css; charset=utf-8`, 1706 bytes.
- La inspección visual de la app confirmó Chat, Trabajo, API, Nube IA y Vista web en la barra izquierda.

## Límites

Esta evidencia valida solo la navegación y la entrega del CSS. No demuestra por sí sola la búsqueda en la WebView ni el flujo visual de cámara de J.A.R.V.I.S.; esas verificaciones siguen en el objetivo general.
