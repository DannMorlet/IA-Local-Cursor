# Modelado con Blender desde Matick

Si el mensaje pide crear o modelar un objeto o escena 3D en Blender, el chat local de Matick lo reconoce por lenguaje natural. Matick le solicita al modelo una descripción JSON, valida la lista de primitivas, materiales, escalas, posiciones y rotaciones, y llama a Blender en modo background. No ejecuta código Python generado por el modelo.

Los archivos `.blend`, la escena JSON y la vista previa se guardan dentro de `Blender/Proyectos`. El adaptador ejecuta el Blender que ya está instalado fuera de Matick y detecta su ubicación mediante PATH o el registro de desinstalación de Windows. En esta PC se verificó Blender 5.2.3 bajo Steam. No se copia, actualiza ni cambia la instalación.

El constructor actual genera escenas con cubos, esferas, cilindros, conos, planos, toros y monkey meshes. No crea todavía geometría arbitraria detallada, rigs, animaciones ni texturas complejas. La carpeta portable depende de que haya una instalación compatible de Blender en la otra PC.
