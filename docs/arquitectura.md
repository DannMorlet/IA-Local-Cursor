# Cómo está conectado Matick

```mermaid
flowchart LR
  UI[Interfaz web local] -->|HTTP localhost| APP[Matick.exe · C# WinForms]
  APP -->|JSON por stdin/stdout| WORKER[motor_tal_worker.py]
  WORKER --> PC[Perfil PC de Morlet\nCUDA → Intel NPU → CPU]
  WORKER --> RETRO[Perfil Retrocompatibilidad\nONNX DirectML → CPU]
  WORKER --> TAL[Tal.gguf]
  WORKER --> AUX[Modelos auxiliares\nvisión, audio y búsqueda]
  APP --> LOCAL[Matick-Local\nmodelos, datos y bibliotecas]
```

## Piezas

- `src/Program.cs` abre la ventana, aloja la interfaz local y pasa a Tal las rutas configuradas.
- `src/GestorMotorTal.cs` inicia y administra el proceso Python. El intercambio de mensajes es JSON por líneas, así que una caída del motor no bloquea la ventana.
- `motor_tal_worker.py` carga Tal y mantiene la sesión. `motor/` contiene los motores de inferencia y herramientas.
- `web/` es la interfaz. `web/matick.js` llama a los endpoints locales de la aplicación.
- `src/RutasMatick.cs` y `matick.local.json` separan rutas del equipo de las rutas del repositorio.

## Perfiles

**PC de Morlet** envía `pc` al trabajador. El trabajador detecta CUDA; si no está disponible, prueba la NPU de OpenVINO; si no, usa CPU. Los botones GPU, NPU y CPU permiten selección manual.

**Retrocompatibilidad** convierte una vez el modelo de Tal a ONNX dentro de `data/directml/` y lo abre con ONNX Runtime DirectML. El proveedor usa una GPU DirectX 12 cuando el controlador y los operadores del modelo son compatibles. Si falla la conversión o la aceleración, el trabajador inicia el motor CPU y mantiene la conversación disponible.

## Rutas locales

Se leen primero las variables `MATICK_*`, después `matick.local.json` y al final se usan valores predeterminados junto al proyecto. La plantilla coloca runtime, modelos y datos en `../Matick-Local`. No añadas esas carpetas al control de versiones.

## Comprobaciones locales

Desde la raíz, compila con:

```powershell
dotnet build .\src\Matick.csproj -c Release
```

Comprueba sintaxis Python sin cargar modelos:

```powershell
python -m compileall -q .\motor .\motor_tal_worker.py .\servidor_interfaz.py
```

Si tienes Node.js, comprueba la interfaz con:

```powershell
node --check .\web\matick.js
```

Los smoke tests de `Matick.exe` validan la aplicación y, en modo motor, necesitan los modelos y el hardware local. Anota cuál prueba ejecutaste; una comprobación de sintaxis no demuestra inferencia en GPU/NPU.
