# Ybot Admin

En este PC abre **Abrir.cmd** desde Windows. Si el panel ya está activo se abre en el navegador. Para detener una instancia iniciada desde el lanzador usa Ctrl+C en su consola.

## Inicio en macOS

Necesitas el repositorio completo, ya que el panel importa módulos del bot. Si te falta `make`, instala las herramientas de Apple con `xcode-select --install`. Si usas Homebrew, instala uv con `brew install uv`.

Configura `MONGO_URL` en el archivo `.env` de la raíz del repositorio o como variable de entorno. Desde la raíz ejecuta:

```sh
make -C admin_local run
```

Dentro de `admin_local` basta con `make`. uv prepara Python 3.11 y las dependencias en un entorno aislado. El primer arranque requiere conexión a internet.

Abre http://127.0.0.1:8787/ y deja la terminal abierta. Para detener el servidor pulsa Ctrl+C. Para ejecutar las pruebas con MongoDB simulado usa `make -C admin_local test` desde la raíz.

## Inicio manual en Debian WSL

Desde la raíz del repositorio, con Python 3.11 o posterior y uv instalado:

```sh
uv venv ~/.venvs/ybot-admin
uv pip install --python ~/.venvs/ybot-admin/bin/python -r admin_local/requirements.txt
~/.venvs/ybot-admin/bin/python admin_local/server.py
```

Abre http://127.0.0.1:8787/ exactamente con esa dirección. El lanzador está preparado para Debian y /home/ernesto/git/ybot. Si mueves el proyecto, ajusta las rutas en Abrir.cmd.

## Uso

El proceso lee MONGO_URL del entorno o del .env raíz y usa la base bot. No inicia Discord. Solo escucha en loopback, sin cuentas de usuario. Cualquier persona con acceso local al PC puede usarlo. No publiques el puerto.

Busca por columnas visibles, clave, ámbito o ID de participante. Pulsa una columna para ordenar. Las fechas del listado usan la hora local y el formulario muestra UTC.

El formulario edita campos existentes. Usa **Editar JSON** para añadir o quitar campos. Conserva los tipos de JSON extendido de MongoDB. Para IDs numéricos largos usa {"$numberLong":"123456789012345678"}. No cambies _id al editar. Las colecciones exp y objetos están declaradas en el bot y sus plantillas son orientativas.

La escritura es directa. No aplica todas las reglas de los comandos de Discord ni sincroniza roles, mensajes o cachés. Cambiar el historial puede alterar rankings y niveles. Si hay un conflicto, actualiza y vuelve a editar. El borrado es permanente.

## Pruebas aisladas

```sh
uv pip install --python ~/.venvs/ybot-admin/bin/python pytest mongomock
~/.venvs/ybot-admin/bin/python -m pytest admin_local/test_admin.py
```

## Perfiles y firmas

El listado usa el nombre sincronizado con Discord y, si falta, el último registrado en los combates del mismo servidor o DM. Puedes buscar por nombre, ID, clase, título o movimiento. Al crear un perfil, selecciona un participante del historial o introduce los dos IDs.

Los cambios de clase actualizan la revisión del selector del bot sin descontar CV. El panel permite asignar títulos sin comprobar logros y editar el segundo movimiento antes del nivel 50. Al vaciar ambos movimientos se quita la firma. La clase exclusiva se ofrece solo a su dueño.


### Sincronización manual de Discord

Configura `DISCORD_TOKEN` en el entorno o en el archivo `.env` de la raíz. Pulsa **Sync Discord** para actualizar todos los jugadores conocidos de todas las secciones. El servidor procesa primero los perfiles pendientes y luego los más antiguos. Puedes cerrar la pestaña y volver a abrirla para ver el progreso. El servidor debe seguir encendido. Si Discord limita las consultas, el proceso espera y continúa automáticamente. Cada instancia del panel ejecuta una sola sincronización a la vez.

La sincronización busca el ID numérico en `bot.members.id` y actualiza `discord_name`, `avatar_url` y `discord_synced_at` (UTC). Los miembros nuevos empiezan con karma cero y descripción vacía. No se modifican los alias locales ni los registros históricos. Si un usuario ya no existe en Discord, se conserva su última información. **Actualizar** vuelve a leer MongoDB sin pedir perfiles a Discord.
