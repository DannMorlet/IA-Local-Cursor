# Guía rápida para colaborar

## Antes de empezar

- Windows 10/11 de 64 bits.
- Git, Python 3.14 de 64 bits y .NET SDK 8.
- Tal y otros modelos locales entregados por Morlet; no forman parte del repositorio.
- Para el perfil NVIDIA: controlador NVIDIA y dependencias CUDA instaladas por el script. Para el perfil retro: un controlador DirectX 12 compatible; la CPU queda como respaldo.

## Preparar el proyecto

1. Clona el repositorio y crea una rama para tu cambio: `git switch -c fix/descripcion-corta`.
2. Copia `matick.local.example.json` a `matick.local.json`.
3. Coloca los modelos en la carpeta local configurada; no los copies al repositorio.
4. Ejecuta en PowerShell `Set-ExecutionPolicy -Scope Process Bypass` y luego `.\Instalar-Dependencias.ps1 -Perfil retro` o `.\Instalar-Dependencias.ps1 -Perfil morlet`.
5. Compila con `dotnet build .\src\Matick.csproj -c Release` y ejecuta `Matick.exe`.

## Enviar un cambio

1. Mantén el cambio acotado a una rama propia.
2. Ejecuta las comprobaciones de Python y JavaScript indicadas en `docs/arquitectura.md`, más la compilación .NET.
3. Describe qué cambia, cómo lo comprobaste y qué hardware/modelos usaste.
4. Abre una solicitud de cambios hacia la rama principal. No subas `matick.local.json`, modelos, conversaciones, cachés, entornos Python ni instaladores de dependencias.

Si algo falla, comparte el mensaje completo de error y las versiones de Windows, Python y GPU/NPU. Nunca compartas claves, conversaciones privadas ni archivos GGUF.
