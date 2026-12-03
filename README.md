# Matick

Matick es una aplicación local para Windows. Este repositorio guarda el código y la interfaz; los modelos, las conversaciones, las cachés y las bibliotecas instaladas se guardan en una carpeta local aparte para que compartir cambios no requiera enviar gigabytes.

Este repositorio corresponde a Matick/Tal. Matick Studio LM es un proyecto separado y no está incluido aquí. El código se puede revisar en GitHub; los pesos GGUF de Tal y otros modelos no se publican con el proyecto.

## Perfiles de compatibilidad

Para enseñarle una respuesta a Tal, abre Matick y pulsa **Enseñar a Tal**. Escribe una pregunta corta y la respuesta que quieres que aprenda, o pulsa **Usar un ejemplo**. Al entrenar, el taller muestra lo que Tal generó antes y después. **Probar en el chat** abre una conversación con esa pregunta. Para corregir una respuesta, selecciona su pregunta en la biblioteca y vuelve a entrenarla.

Cada lección ajusta la capa de salida del modelo en CPU. El ajuste se aplica a la pregunta enseñada y admite cambios de mayúsculas, espacios y signos al principio o al final. Se guarda en la carpeta de datos y puede usarse tras cerrar la aplicación.

- **Automático** intenta usar la GPU NVIDIA con CUDA, la NPU de Intel y después la CPU. También puedes elegir el dispositivo manualmente.
- **Modo compatible** intenta ejecutar Tal con ONNX Runtime DirectML en una GPU compatible con DirectX 12 de AMD, Intel o NVIDIA. Si falla, prueba la CPU con OpenVINO y después con PyTorch.

DirectML sirve como ruta amplia para equipos existentes. Microsoft mantiene esa ruta para compatibilidad; para nuevos desarrollos de Windows 11 24H2+ recomienda WinML.

## Dónde van los archivos locales

`matick.local.json` es privado y Git lo ignora. Copia `matick.local.example.json` y ajusta las rutas si tu distribución es distinta. La plantilla usa rutas relativas al proyecto:

```text
C:\IA\Matick\                    código compartible
C:\IA\Matick-Local\runtime\     Python y bibliotecas instaladas
C:\IA\Matick-Local\models\      Tal.gguf y modelos de visión/audio
C:\IA\Matick-Local\models\Embedding Gemma 2\
C:\IA\Matick-Local\data\        conversaciones, índices y cachés
```

Coloca `Tal.gguf`, `mmproj-Tal-Vision.gguf` y `mmproj-Tal-Audio.gguf` en `models`. Los dos GGUF de Embedding Gemma 2 van en `models\Embedding Gemma 2`. Los modelos no se incluyen en Git ni en el instalador ligero: cada colaborador debe recibir los archivos que tenga autorización para usar.

## Preparar un equipo colaborador

1. Instala Python 3.14 de 64 bits y abre esta carpeta del proyecto. El SDK de .NET 8 solo hace falta para compilar el código.
2. Copia `matick.local.example.json` como `matick.local.json` y coloca los modelos locales indicados arriba.
3. Abre PowerShell en esta carpeta y ejecuta `Set-ExecutionPolicy -Scope Process Bypass`.
4. Para GPU DirectX 12 de AMD/Intel/NVIDIA con CPU de respaldo, ejecuta `.\Instalar-Dependencias.ps1 -Perfil retro`. Para NVIDIA CUDA, ejecuta `.\Instalar-Dependencias.ps1 -Perfil morlet`.
5. Compila la aplicación con `dotnet build .\src\Matick.csproj -c Release`, o ejecuta el instalador de Windows preparado para esta versión.

El instalador de dependencias crea un entorno Python local si encuentra el lanzador `py.exe`; descarga las bibliotecas fuera del repositorio. El perfil retro conserva una instalación CUDA existente. La primera ejecución de DirectML convierte `Tal.gguf` a ONNX y guarda esa conversión dentro de `data`. El instalador `.exe` trae Matick y .NET; cada equipo prepara Python, bibliotecas y modelos aparte. Consulta [docs/instalacion.md](docs/instalacion.md).

## Guía para contribuir

Consulta [CONTRIBUTING.md](CONTRIBUTING.md) para crear ramas, ejecutar las comprobaciones y enviar cambios. [docs/arquitectura.md](docs/arquitectura.md) explica cómo se conectan la interfaz, la aplicación Windows y Tal.

## Archivos principales

- `src\`: aplicación Windows, servidor local y gestión del proceso de Tal.
- `motor\` y `motor_tal_worker.py`: inferencia, visión, audio, matemáticas, búsqueda y rutas de compatibilidad.
- `web\`: interfaz de Matick.
- `pruebas\`: comprobaciones, ejemplos y datos pequeños de validación.
- `Instalar-Dependencias.ps1` y `requirements-*.txt`: instalación de bibliotecas fuera del repositorio.
- `Matick-Setup.iss` y `Empaquetar-Instalador.ps1`: receta para generar el instalador de Windows.

No subas `matick.local.json`, modelos, datos de conversaciones, entornos Python, cachés ni respaldos al repositorio.
