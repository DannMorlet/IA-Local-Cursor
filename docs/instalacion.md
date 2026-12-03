# Instalar Matick en otra PC

El instalador incluye Matick, su interfaz y el motor de la aplicación. Los modelos Tal y Embedding Gemma 2, Python y sus bibliotecas se preparan aparte; así el instalador no lleva varios gigabytes.

## Requisitos

- Windows 10/11 de 64 bits con Microsoft Edge WebView2 Runtime.
- Python 3.14 de 64 bits.
- Los archivos de modelos autorizados por Morlet:
  - `Tal.gguf`
  - `mmproj-Tal-Vision.gguf`
  - `mmproj-Tal-Audio.gguf`
  - Los dos GGUF de Embedding Gemma 2, si se necesita búsqueda multimodal.
- Conexión a Internet para descargar las bibliotecas Python durante la preparación.

## Pasos

1. Ejecuta `Matick-Setup-0.2.9.exe`. La ruta sugerida es `C:\IA\Matick`; el instalador crea `C:\IA\Matick-Local` para el entorno Python y los datos locales.
2. Si esa PC aún no tiene Python 3.14 de 64 bits, instálalo y después abre el acceso directo **Preparar Matick (Retrocompatibilidad)** o **Preparar Matick (PC de Morlet)** en el menú Inicio.
3. Copia `Tal.gguf` y sus dos archivos auxiliares en `C:\IA\Matick-Local\models`. Coloca los GGUF de Embedding Gemma 2 en `C:\IA\Matick-Local\models\Embedding Gemma 2`.
4. Abre Matick y elige un perfil. Para NVIDIA con CUDA usa **Compatibilidad PC de Morlet**; para probar GPU DirectX 12 de AMD/Intel/NVIDIA usa **Retrocompatibilidad**.

El instalador no altera archivos dentro de `Matick-Local` al actualizar Matick. La primera conversión ONNX de DirectML y las cachés permanecen en esa carpeta.

## Perfiles y respaldo

- **PC de Morlet** usa la ruta CUDA cuando PyTorch reconoce una GPU NVIDIA compatible.
- **Retrocompatibilidad** intenta DirectML mediante su propio entorno ONNX Runtime. Si DirectML no puede iniciar, Tal puede continuar con CPU y debe indicar ese respaldo en el estado del motor.
- El perfil automático prueba los aceleradores disponibles y deja CPU como última opción. Que un dispositivo aparezca en Windows no demuestra que el motor pueda usarlo; revisa el nombre del motor activo.
- En la PC de Morlet se comprobó una operación CUDA en RTX 5060, una suma OpenVINO en Intel AI Boost y una generación corta de Tal con DirectML. Esos resultados no representan una prueba en AMD, Intel Arc ni otras PCs. Consulta [`COMPATIBILIDAD-PC-MORLET.md`](COMPATIBILIDAD-PC-MORLET.md).
