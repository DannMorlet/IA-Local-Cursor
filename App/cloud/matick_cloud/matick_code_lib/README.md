# Biblioteca Python de Matick Code

Matick Code ejecuta Python portable y agrega esta biblioteca al ejecutar scripts mediante su herramienta. Expone `MATICK_CODE_HOME` y `MATICK_CODE_LIB` en el proceso hijo.

```python
from matickcode import proyecto, ruta_proyecto, leer_texto, escribir_texto, camara
print(proyecto())
escribir_texto("salida/nota.txt", "Hola desde Matick Code")
print(leer_texto("salida/nota.txt"))
print(camara.posicion())
```

`matickcode.camara` expone de forma segura (sin contraseñas ni tokens): `posicion()`, `recuerdos()`, `ultima_captura()`, `analizar_captura()` y `ejecutar_camara(accion, ...)`.

Las rutas de las funciones de archivo se resuelven desde la carpeta de trabajo y no aceptan salir de ella. Esto no convierte al intérprete en un entorno aislado: el código conserva los permisos del usuario. Para otros lenguajes se mantienen los runtimes portables existentes de Matick.
