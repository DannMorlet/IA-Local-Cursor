# Guía sencilla para enseñar y entrenar a Tal

**Para:** Matick.exe`n`n**Actualizada:** 3 de diciembre de 2026

## Enseñar una respuesta

1. Abre Matick.exe y selecciona **Enseñar a Tal**.
2. En **Enseñar una respuesta**, escribe la pregunta completa como la dirías en el chat y la respuesta que quieres que Tal aprenda.
3. Pulsa **Ver cómo responde ahora** para comparar su respuesta actual.
4. Pulsa **Guardar y enseñar esta respuesta**.
5. Abre un chat nuevo y vuelve a hacer la pregunta para comprobarla.

Escribe una respuesta breve y directa. Una lección describe una pregunta y una respuesta esperada; no agregues instrucciones para hacer varias cosas en el mismo ejemplo.

## Enseñar varios ejemplos

1. En la ventana **Enseñar a Tal**, abre **Entrenar con mis ejemplos**.
2. Elige un archivo `.csv` o `.json`.
3. CSV: usa las columnas `pregunta` y `respuesta`. JSON: usa una lista de objetos con esos mismos campos.
4. Revisa la vista previa y cualquier aviso. La revisión no guarda los ejemplos.
5. Pulsa **Entrenar con estos ejemplos** cuando estén listos.

Se admiten hasta 100 ejemplos por archivo y 240 bytes por pregunta y por respuesta. Corrige las filas marcadas en la pantalla y vuelve a cargar el archivo.

## Entrenamiento continuo

1. En la misma pestaña, busca **Entrenamiento continuo de Tal**.
2. Para familiarizarte, deja **Prueba · 10 segundos**. Después puedes elegir 1 minuto, 1 hora o 24 horas.
3. Pulsa **Iniciar entrenamiento**. Para duraciones de 1 hora o más, lee y confirma el aviso antes de comenzar.
4. Mira **Tiempo activo**, los ejemplos que se usan, las preguntas para comprobar respuestas, el último guardado y la carpeta del resultado.
5. **Pausar y guardar** conserva un punto de recuperación. **Reanudar** continúa ese trabajo. Si la aplicación se cierra o el equipo se reinicia, busca el trabajo y usa **Recuperar trabajo** cuando esté disponible.

El cálculo del entrenamiento usa tiempo activo. La preparación inicial se muestra aparte y la suspensión de Windows no cuenta como tiempo entrenado. Para que una sesión acumule 24 horas, deja el equipo encendido y despierto; si se suspende, el trabajo puede continuar al volver, pero el reloj activo se detiene durante la suspensión.

## Entender el resultado

El archivo candidato se guarda en la carpeta que muestra Matick. Tal base permanece intacto. La etiqueta **Aprobado** significa que el candidato pasó la pérdida de validación, la revisión del banco general y las preguntas reservadas del proyecto. Si aparece **No aprobado**, el candidato queda aparte y no reemplaza automáticamente a Tal base.

La calidad se muestra como valores entre 0 y 1: un valor mayor indica más coincidencia de palabras con las respuestas esperadas en esa prueba. **Global** combina las pruebas; **tuyas** mide las preguntas reservadas del proyecto, y **general** mide el banco público. No es una calificación universal de inteligencia ni una garantía de que responda bien cualquier pregunta.

## Si algo no empieza

- Confirma que no haya otro trabajo de Tal ejecutándose.
- Revisa los avisos del archivo antes de entrenar por lotes.
- Busca el identificador y la carpeta del trabajo en el panel; cada entrenamiento tiene su propio resultado.
- Si una prueba no aprueba, conserva el informe y los ejemplos corregidos para otra corrida. No borres el GGUF base para intentar instalar un candidato.
