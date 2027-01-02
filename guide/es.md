# Guía de uso de UnityTranslator

## Área de trabajo

La barra lateral agrupa preparación, traducción/revisión y entrega. Arrastre los separadores para ajustar la lista y los editores de origen/traducción etiquetados. Abajo, cambie entre **Comparación de textos** y **Referencias y comprobaciones**; los avisos siguen visibles. **Herramientas del registro** contiene historial, nuevos candidatos, plurales y eliminación del borrador. **Acciones masivas** contiene operaciones de página/filtro/proyecto con sus vistas previas y confirmaciones. Guardar y aprobar siguen siendo pasos distintos. Los formularios se desplazan en ventanas pequeñas (mínimo 900 × 740).

## Contexto de diálogo verificado

La preparación del piloto muestra la fase de registros o contexto antes de enviar solicitudes al modelo. Un proyecto grande puede necesitar una primera revisión del contexto. Cancelar detiene la preparación de forma segura; el cierre espera la limpieza. Reanuda el piloto guardado con Continuar sin recrear el proyecto.

En los ajustes avanzados del modelo, **Usar diálogos vecinos verificados** es opcional y está desactivado de forma predeterminada. Los segmentos Ren’Py compatibles muestran el orden de origen y aportan hasta dos réplicas anteriores y posteriores. Opciones, condiciones, saltos, llamadas, sintaxis desconocida y límites de archivos cortan la ventana; las plantillas solo enlazan réplicas de un mismo bloque. Las tablas de términos Unity y las fuentes sin orden demostrado siguen aisladas. La revisión muestra referencias que pueden reducirse según el presupuesto. Cambiar de modo exige un piloto revisado coincidente. Se conservan tareas, traducciones, borradores y aprobaciones existentes; no se garantiza mayor naturalidad.

## Instalación e idioma

En Windows x64, extrae **todo** el ZIP de la aplicación en una carpeta independiente y
abre `UnityTranslator.exe`. El paquete preparado no necesita Python. Desde el código fuente:

```powershell
uv sync --locked --extra ui
uv run --extra ui unitytranslator gui
```

El idioma inicial es inglés. **Language**, junto a **Help**, permite elegir entre ocho
idiomas. La elección se aplica al volver a abrir la aplicación y no cambia los idiomas
de origen y destino del proyecto.

## Traducir

1. **Proyecto:** elige la carpeta del juego, otra carpeta para el proyecto y los códigos
   de idioma. Abre un proyecto existente para continuar el trabajo.
2. **Textos:** analiza la compatibilidad, selecciona una fuente admitida y extrae los textos.
   La extracción y la instalación se comprueban por separado.
3. **Modelo:** inicia LM Studio o llama-server y carga tú mismo el modelo. Introduce la
   dirección local y el identificador del modelo, y prueba la conexión.
   La prueba muestra el tiempo transcurrido y la velocidad de respuesta, y se puede
   cancelar.
4. **Glosario:** añade opcionalmente nombres protegidos, términos preferidos y reglas de estilo.
5. **Traducir:** realiza y revisa primero una prueba representativa; después inicia el
   trabajo completo. Selecciona de 1 a 36 solicitudes paralelas según la capacidad del
   servidor. Minimizar no detiene la traducción. La pausa espera las solicitudes activas;
   cancelar interrumpe las tareas del cliente.
   Cerrar la aplicación o abrir otro proyecto pausa el trabajo en curso; reanúdalo
   explícitamente. Si el servidor del modelo sigue sin estar disponible, el trabajo se
   pausa sin gastar los intentos de los registros.
   Los marcadores `%d`, `%s` o `%(name)s` de los textos de interfaz de Ren'Py y las
   etiquetas de texto propias emparejadas, como `{shake}…{/shake}`, deben conservarse sin
   cambios; los proyectos antiguos activan estas comprobaciones al volver a extraer con
   `--format-rules renpy-text-v3`.
   Las etiquetas propias autocerradas que registra el juego, como `{energy=-5}`, también
   deben conservarse sin cambios. Los proyectos nuevos las comprueban; los antiguos
   activan esta comprobación con `--format-rules renpy-text-v4` o con
   **Actualizar las reglas de texto de Ren'Py a renpy-text-v4 en esta extracción**
   en **Textos**.
   Si hay trabajos de traducción sin terminar, el programa los enumera y solo los cancela
   si lo aceptas, junto con la extracción guardada. Durante la extracción, **Textos**
   muestra el paso actual (lectura, verificación, comparación, escritura) y su progreso.
   Tras esta actualización, un trabajo por lotes necesita un nuevo piloto revisado.
6. **Revisión:** compara, corrige, guarda y aprueba. Guardar un borrador no lo aprueba.
   La aprobación por página afecta solo a los registros aptos seleccionados. Para aprobar
   todas las traducciones, acepta primero el alcance y las advertencias; después escribe
   exactamente la frase indicada y pulsa el botón final. Puedes cancelar en ambos pasos.
   Se excluyen borradores y errores de formato; si cambia la lista, no hay aprobación parcial.

Las nuevas extracciones de Ren'Py también leen hablantes escritos como `mc.name "…"`, `girls[0] "…"` o `e"…"`, y líneas `call … from` o `label` con espacios adicionales. Los proyectos existentes mantienen su lectura anterior hasta que vuelvas a extraer; se conservan las identidades de los registros, las traducciones y las aprobaciones existentes.

**Glosario** > **Marcadores de control fijos** protegen literales que el código de un juego prueba en el texto mostrado, como una opción de menú que termina en ` (disabled)`. **Buscar candidatos en fuentes verificadas** los enumera con evidencia de código sin ejecutar el juego; revisa cada fila y luego guarda. El modelo no puede cambiar, mover, eliminar ni añadir un marcador guardado, y tales traducciones no pueden aprobarse ni exportarse. Guardar marcadores requiere un nuevo piloto revisado.

**Glosario** > **Etiquetas solo de presentación** enumera las etiquetas de texto personalizadas de Ren'Py de un juego que solo cambian el color o el tamaño del texto, como una línea roja de requisito bajo una opción de menú. Otras etiquetas personalizadas añaden un aviso de revisión, ya que una etiqueta puede cambiar las palabras que encierra. **Buscar etiquetas personalizadas en las fuentes** cuenta las etiquetas personalizadas en los registros del proyecto sin ejecutar el juego; mantén solo las etiquetas que nunca cambian las palabras y luego guarda. Las etiquetas guardadas permanecen protegidas y marcadas; solo deja de aparecer su aviso de revisión para nuevas traducciones.

En **Glosario** > **Terminología**, **Se aplica a** limita un término a todo el texto, a **Interfaz y menús**, a **Etiquetas de interfaz (texto completo)** (todo el texto visible debe ser el término, así que Save coincide con un botón Save pero no con la opción Save money) o a **Diálogo y narración**. Un término fuera de su ámbito no se envía al modelo ni se señala como término del glosario que falta. **Aplicar plantilla…** ofrece un glosario y un estilo iniciales para el par de idiomas del proyecto, como **Novela visual para adultos en turco** para inglés a turco. La vista previa enumera los términos que se añadirán, los conflictos con sus entradas (las suyas siempre se conservan) y los textos de estilo, y cuenta los registros que se marcarán como afectados. También muestra cuánto espacio deja cada texto de estilo en una solicitud con la configuración de su último trabajo y avisa cuando los registros largos podrían fallar. Al aplicarla se crean nuevas versiones del glosario y del estilo que puede editar como cualquier otra; **Restaurar el glosario/estilo anterior** vuelve a seleccionar las versiones anteriores a la última aplicación y enumera lo que cambia; guardar o restaurar otro glosario o estilo termina esta opción. Un glosario con términos limitados necesita esta versión o una posterior.

Cuando los registros pendientes repiten el texto de otros, **Iniciar tarea masiva de traducción** puede enviar un registro por cada grupo repetido al modelo. Cuando todos los registros en cola han terminado, los demás reciben su traducción sin avisos como un candidato de memoria de traducción no aprobado; una tarea cancelada no ofrece nada. **Reutilizar memoria de traducción** también puede emparejar líneas de Ren'Py iguales por hablante entre sentencias. La velocidad y el tiempo restante se calculan con el tiempo real transcurrido.

## Copias, instalación y distribución

Exporta JSON o una copia de seguridad del proyecto. Cierra el juego antes de preparar
el plan de instalación. Revisa los archivos nuevos y confirma la instalación por separado.
Abre tú mismo el juego y comprueba caracteres, diseño y significado. La aplicación al
juego sigue siendo experimental.

Desinstala los añadidos desde el proyecto original. No sobrescribas ni borres a ciegas
`winhttp.dll`/`doorstop_config.ini` y no reinicies el inventario original.
Consulta la [guía para desarrolladores](../docs/installation.md).

Quien recibe un ZIP compartible usa `Kur.cmd` para elegir la carpeta de la misma versión
del juego y `Kaldir.cmd` para retirar únicamente los añadidos propios sin modificar.
No necesita modelo ni UnityTranslator. Conserva las licencias y fuentes incluidas.
No se admiten todos los juegos Unity y las comprobaciones no garantizan la calidad.
Algunos diagnósticos técnicos conservan el idioma original.


Los idiomas de origen y destino del juego son independientes del idioma de la interfaz. Usa ja para japonés, it para italiano o pt-BR para portugués brasileño; también puedes introducir otros códigos. El idioma de origen debe existir en el juego. Se rechazan las columnas ausentes o ambiguas. El modelo debe admitir el par. Se conservan los idiomas, las aprobaciones y las reglas de estilo de proyectos existentes; revisa las reglas antiguas específicas de un idioma. Comprueba fuentes, diseño RTL y plurales con un parche pequeño antes de compartirlo. El inglés también puede ser el idioma de destino.

## Krypta FM

Para la versión compatible de Krypta FM, elija origen `en` y destino `tr`. El perfil 2 cubre 449 campos de 34 TextAssets y una tabla del diario; quedan excluidas dos fuentes y otros textos de interfaz o imágenes. Se conservan las identidades y aprobaciones.

Tras revisar y aprobar las traducciones, cierre el juego y revise en «Aplicar al juego» el plan de los dos archivos nuevos: `winhttp.dll` y `doorstop_config.ini`. El runtime experimental permanece en el proyecto separado; no se sustituyen archivos originales. Retire los añadidos desde el mismo proyecto. La exportación de textos no es un instalador; los ZIP de instalación también admiten la versión Krypta en→tr verificada. El destinatario ejecuta Install.cmd, revisa el plan y escribe INSTALL; Uninstall.cmd elimina solo los añadidos propios sin cambios. La combinación portátil tiene pruebas sintéticas; su prueba específica dentro del juego queda pendiente. Se observaron inicio/menú, opciones, entrada al juego, pausa y subtítulos. Otras pantallas, cambios de idioma y disposición del texto requieren revisión manual; una etiqueta larga puede superponerse a su explicación.

En la configuración avanzada del modelo, "Razonamiento del modelo" controla el paso de pensamiento del modelo. "Predeterminado del servidor" mantiene el comportamiento del servidor. "Presupuesto adaptativo (llama.cpp)" permite que el modelo piense en proporción a cada registro: el texto de interfaz corto recibe un presupuesto de pensamiento pequeño, mientras que el texto largo y el diálogo vecino verificado reciben más. Esto puede hacer que los trabajos sean mucho más rápidos sin cambiar el razonamiento a "Desactivado". "Desactivado" deshabilita el pensamiento para LM Studio y llama.cpp y puede reducir la calidad del texto que depende del contexto. El soporte depende del modelo y el servidor cargados; una opción no compatible puede detener el trabajo. El informe piloto muestra cuánto razonó el modelo. Cambiar esta configuración requiere un piloto revisado correspondiente.

## Traducción Ren'Py

En Textos, selecciona el motor y analiza el juego. Un archivo
`game/tl/<idioma>/*.rpy` lee toda la carpeta de idioma. Los `.rpy` originales,
`_ren.py` verificados y archivos RPA-3.0 con fuentes se comprueban mediante contratos
de comportamiento comparados con Ren'Py 8.1.2 y 8.3.6; la versión por sí sola no
concede soporte. Se admiten conjuntos grandes y contenedores sin solapamientos;
se rechazan rutas o nombres base de fuentes coincidentes. Se cubren diálogos de una
línea con atributos de personaje y temporales `@`, `nointeract`, claves explícitas
`_()` y textos de menú. El diálogo del menú debe preceder a las opciones y no puede
mezclarse con títulos. Quedan excluidos los grupos voice/nvl, diálogos multilínea,
texto dinámico, scripts solo compilados y textos en imágenes. Revisa las exclusiones.
No se ejecuta código del juego. Los grandes resultados pueden dividirse en archivos
numerados; conserva junto todo el árbol exportado.

Los ZIP de instalación requieren Ren'Py `8.1.2.23090503` (formato 3) o una familia de ejecución coincidente (formato 4, más abajo); los metadatos privados de repositorios, herramientas de IA o credenciales bloquean el empaquetado de la copia.

Usa el modelo, piloto, borradores y revisión humana existentes. Las traducciones
anteriores de las plantillas quedan en el historial para lectura. Tras aprobar,
introduce un identificador Ren'Py de destino, como `turkish`; no se convierte
automáticamente el código de idioma. Termina o descarta los borradores.
El exportador nativo prepara los archivos en el proyecto; las traducciones aprobadas
contradictorias de una clave global bloquean la exportación.

**Crear ZIP de instalación Ren'Py** empaqueta traducciones aprobadas para la versión coincidente con un EXE en la raíz. Extraiga el ZIP fuera del juego y ejecute `Install.cmd`. Elija una vez la carpeta original, revise el plan y escriba `INSTALL`. No se copia el juego ni se reemplazan archivos existentes; los conflictos detienen la instalación. Solo se añaden traducciones, `Play-Translated.cmd` y pequeños recibos. No hace falta una copia de seguridad de los originales.

Las versiones distintas de 8.1.2 solo obtienen un ZIP de formato 4 cuando su motor Ren'Py coincide con una familia de ejecución incluida; la página Exportar indica la familia y su estado de evidencia antes de crear el ZIP. Las familias actuales solo tienen evidencia estática, por lo que la instalación es un piloto sobre una copia completa de la carpeta del juego: revise primero con `Install.cmd -GameFolder "<copia>" -ReviewOnly` (no se escribe nada ni se abre un selector de carpeta), luego ejecute `Install-Pilot.cmd`, elija la copia y escriba `PILOT`. Deje intacto el juego original. Cuando sus comprobaciones del motor coinciden y ningún script del juego entra en conflicto con él ni define su propio idioma predeterminado o fijo, el ZIP también añade un pequeño selector de idioma fijo: en el juego, Alt+L alterna entre el idioma original sin traducir del guion y la traducción (no otra traducción incluida en el juego), y Ren'Py recuerda la elección para los inicios normales. Alt+L se basa solo en el código fuente del motor y aún no se ha probado en un juego en ejecución. `Play-Translated.cmd` vuelve a seleccionar la traducción cada vez que Ren'Py reinicia el juego (inicio, vuelta al menú principal, final del juego), después de cada carga y en las repeticiones; no hay un lanzador del idioma original. Antes de `Remove.cmd`, vuelva al original con Alt+L y cierre el juego. `Remove.cmd -GameFolder "<copia>" -ReviewOnly` muestra el plan de eliminación sin escribir nada; borre solo los archivos `.rpyc` que indique en `unowned_compiled_sidecars`, incluido `game/unitytranslator_language_selector.rpyc`. Mientras queden archivos modificados o desconocidos en la carpeta de la traducción, la eliminación conserva el selector para que Alt+L siga funcionando; ejecute `Remove.cmd` de nuevo cuando ya no estén. Si la página Exportar indica que no se añadió el selector, los inicios normales de esa copia mantienen la traducción hasta que `Remove.cmd` quite el parche; si indica que el juego fija un idioma, los inicios normales pueden usar el idioma del juego, y `Play-Translated.cmd` sigue seleccionando la traducción. Las demás versiones se rechazan con el motivo.

`Play-Translated.cmd` en el juego selecciona el idioma traducido. Se usan las partidas normales. Jugar puede cambiar partidas, cachés, registros y bytecode; desinstalar no restaura progreso anterior.

Conserve el ZIP para `Remove.cmd`. Cierre el juego y elija la misma carpeta. Solo se eliminan añadidos propios sin cambios; se conservan archivos modificados/enlazados/desconocidos y recibos. Si se generaron `.rpyc` de la traducción o del selector de idioma, la eliminación se detiene antes de borrar nada y los indica: revise/elimine manualmente solo esos archivos y reintente. No borre otros `.rpyc` del juego. Los ZIP antiguos mantienen la copia completa.

Tras una actualización del juego o del AIO, un ZIP existente deja de coincidir: vuelva al original con Alt+L si el ZIP lo añadió y cierre el juego, quite el parche anterior con su propio `Remove.cmd`, actualice el juego, vuelva a extraer y revisar, y después exporte e instale un ZIP nuevo; las comprobaciones del destinatario rechazan un juego cambiado (el formato 4 compara los hashes de entrada del juego vinculados al ZIP; el formato 3, el inventario de la versión).

Si vuelve a extraer tras una actualización y faltan archivos de script leídos antes o no se pueden leer, el programa no guarda nada, los enumera y pregunta. La pregunta cuenta todos los registros que saldrían de la lista activa, incluidas líneas de otros archivos que ya no se pueden identificar con seguridad; sus traducciones permanecen en el proyecto y vuelven cuando el texto se puede leer de nuevo. Un piloto revisado sigue siendo válido mientras como máximo el 5 % de los registros sean nuevos o hayan cambiado; la nota del trabajo por lotes muestra cuántos. Un trabajo que usa diálogo vecino verificado y se preparó antes de la actualización no se puede reanudar: cancélelo e inicie un nuevo trabajo por lotes; las traducciones terminadas se conservan. Los demás trabajos se pueden reanudar y omiten los registros cuyo origen cambió. Si falta el archivo o paquete al que se vinculó primero el proyecto (el primero por nombre en la primera extracción), la extracción se rechaza hasta que vuelva.

CLI: `export-renpy-zip --game ... --project ... --language turkish`.

En la página Exportar, **Comprobar fuentes del juego** enumera los caracteres de las traducciones actuales y las letras habituales del idioma de destino que faltan en los archivos de fuente de la carpeta del juego y de sus archivos comprimidos, y las líneas de script donde se nombran esos archivos; solo lee archivos y no puede saber qué fuentes usa el juego. Todavía no se admite reemplazar fuentes; revise en el juego las fuentes, el diseño y otras escenas.

Si el informe del piloto muestra un trabajo en curso, actualízalo cuando se detenga. Un piloto cancelado puede evaluarse si se intentó toda la muestra necesaria y existen resultados completos. La evaluación habilita el trabajo completo con los mismos ajustes y fuentes; no aprueba traducciones.

Tras revisar la prueba, los cambios guardados de glosario/estilo se aplican a nuevas solicitudes sin repetirla. Las solicitudes en curso conservan sus reglas originales; las traducciones existentes no cambian. Revisa los registros afectados y vuelve a traducirlos explícitamente si hace falta. Usar los ajustes del piloto revisado restaura el modelo y la generación, conservando el glosario/estilo actual.

En Revisión, Volver a traducir los registros de esta página envía hasta 200 registros de la página filtrada visible a la cola común con el modelo actual y el glosario/estilo guardado. Se requiere una prueba revisada con los mismos ajustes. Se excluyen borradores y registros en curso. El texto aprobado sigue seleccionado; los nuevos candidatos aparecen en el historial. La pestaña Traducir muestra el progreso.

En Revisión, **Acciones en lote** permite aprobar traducciones no vacías exactamente idénticas al original o devolver las vacías a Pendiente. Abarca todas las páginas de los filtros actuales, con recuento y ejemplos antes de confirmar. Borre los filtros para abarcar todo el proyecto. Se excluyen borradores, registros en cola/en proceso y aprobaciones existentes. Una copia puede ser una frase sin traducir: aprobarla es su decisión explícita. Devolver vacíos conserva el historial y no envía solicitudes al modelo; después inicie un trabajo en Traducir con el piloto revisado habitual.

Al devolver traducciones vacías a Pendiente, se permiten entradas de trabajos pausados. La vista previa las cuenta; al reanudar se omitirán las entradas antiguas porque cambia la versión del registro. Se conserva el historial. Otras entradas en cola/en proceso siguen bloqueando la acción; los registros excluidos se distinguen de la ausencia de coincidencias.

**Acciones en lote** > **Reutilizar memoria de traducción** ofrece la traducción aprobada de un registro a otros registros con exactamente el mismo texto de origen, reglas de texto, categoría, contexto y vecinos de diálogo. Cubre todo el proyecto, no solo las páginas filtradas. Opcionalmente, también reutiliza traducciones de modelos no aprobadas y sin advertencias realizadas con la configuración del modelo actual y el glosario/estilo, y añade candidatos solo de historial a registros que ya tienen una traducción no aprobada. La vista previa cuenta los nuevos candidatos, conflictos (fuentes con traducciones diferentes; nada se reutiliza para ellos) y registros omitidos antes de que confirme. Los candidatos nunca se aprueban y nunca reemplazan una aprobación, un borrador o una traducción actual; la revisión e historial los etiquetan como **Memoria de traducción** con su registro de origen. Un texto de origen igual puede necesitar una traducción diferente, así que revise cada uno.

**Acciones en lote** > **Ejecutar revisor local** es opcional y se ejecuta solo cuando lo confirmas. Primero, inicia tu servidor local y carga el modelo tú mismo; la aplicación nunca inicia ni descarga uno, y se detiene con un mensaje si no se puede alcanzar el servidor. Envía cada traducción actual que coincida con los filtros y que aún no se haya revisado con la misma configuración, en partes de 500, al modelo seleccionado en **Modelo**, el cual solo puede añadir códigos de error (significado, omisión, adición, terminología, tono, gramática) y una nota breve. Revisión e historial los muestran como **Revisor local** con el modelo que los produjo. Nunca cambian el texto, los estados, las comprobaciones o las aprobaciones, y permanecen con el texto revisado: después de una edición, dejan de aplicarse. **Pausar revisión local** espera a las solicitudes activas; **Reanudar revisión local** continúa los mismos registros con el mismo modelo. **Cancelar revisión local**, cerrar el proyecto o la aplicación, o una parada del servidor mantienen las revisiones completadas; ejecutar el revisor de nuevo con los mismos filtros y configuración continúa donde se detuvo. Mientras se ejecuta, los trabajos de traducción y otras solicitudes al modelo esperan; páusalo para ejecutarlos. Las sugerencias del modelo pueden ser erróneas; tu revisión decide.

Los filtros de revisión también pueden reducir la lista por prefijo de ruta de archivo, prefijo de clave de registro (por ejemplo, `dialogue/start`), locutor exacto (`narrator` para narración), origen de la traducción y resultado del revisor local. **Acciones en lote** > **Aprobar traducciones filtradas** aprueba las traducciones actuales de cada registro que coincida con estos filtros, en todas las páginas. Los registros marcados como Necesita revisión y los registros con códigos del revisor local se omiten a menos que los incluyas en el primer diálogo; los borradores, los registros en cola, los problemas de formato o de marcador de control y las aprobaciones existentes siempre se omiten. La vista previa muestra los filtros, los recuentos, los motivos de exclusión y ejemplos; confirma que los revisaste y luego escribe la frase que se muestra. Si la selección cambia antes de que confirmes, no se aprueba nada y vuelves a abrir la vista previa. El proyecto registra qué traducciones cubrió cada una de estas aprobaciones. No hay un deshacer masivo, así que comprueba primero los filtros y los ejemplos.
