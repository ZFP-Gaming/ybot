# Ybot

## Comandos con /

Al iniciar, el bot sincroniza los comandos globales para usarlos en servidores. Los comandos de texto y sus alias siguen disponibles. Ejecuta `python bot.py --check` para ver la lista local sin conectarte a Discord.

- En `/pelea`, usa una mención o `<personaje>` en **p1**. Deja **p2** vacío para desafiar a ese rival o completa ambos campos para enfrentar a dos rivales.
- Usa `/nivel`, `/logros` o `/winrate` sin opciones para consultar tu cuenta. Puedes elegir otro jugador o, en `/winrate`, escribir un personaje sin los signos `< >`.
- Death Battle también incluye `/top`, `/clase`, `/titulo` y `/personalizar`.
- Están disponibles `/karma`, `/sonidos`, `/ping`, `/info` y `/random`. En `/random` separa las opciones con comas.
- Con el permiso **Administrar servidor**, usa `/ficha` con la acción `on` u `off` para configurar la autoconexión.

## Enviar mensajes con el bot

Con el rol `admin`, usa `/habla canal:#arena mensaje:¡Ya está disponible el nuevo parche!`. Elige cualquier canal de texto, hilo o chat de voz del servidor donde el bot pueda escribir. Solo tú verás la confirmación con el enlace. Se admiten hasta 2000 caracteres y menciones de usuarios, sin avisos a roles ni a todo el servidor.

Desde tu canal privado del servidor, escribe `y echo Hola @martina, ¿vienes?`. El bot busca el **nombre de usuario** en el servidor y publica el mensaje con la mención en `#general`. No hace falta seleccionar a la persona en el autocompletado ni darle acceso al canal privado. `y habla` sigue funcionando igual que `y echo`; sustituye `y` si configuraste otro prefijo.

Si el nombre no coincide con una cuenta o hay varias coincidencias, se publica como texto. También puedes usar `<@ID_DE_USUARIO>` con el ID numérico. El bot no notifica a roles ni a `@everyone` o `@here` con este comando.

## Death Battle

Escribe `y pelea @Martina` para desafiar a Martina tú mismo. Selecciona al usuario en las menciones de Discord: escribir `Martina` no inicia una pelea. Si el rival es un personaje, pon su nombre entre `< >`, incluso si contiene espacios: `y pelea <la pala>`. Para enfrentar a otros dos rivales, usa `y pelea @Martina @Leo`, `y pelea @ernesto <la pala>` o `y pelea <Mago Lunar> <Dragón>`. También puedes mencionar bots. `battle` y `deathbattle` funcionan igual; sustituye `y` por el prefijo configurado.

Ambos rivales empiezan con 100 puntos de vida. La cartelera muestra sus avatares o iniciales, y el bot actualiza el mismo mensaje en cada turno con la jugada, el daño y la vida restante. Gana quien deje al rival en cero o lo haga huir. Si un golpe deja a un rival con entre 1 y 10 PV sin activar una salvación, tiene un 1 % de probabilidad de huir. En ese caso, el bot reacciona al mensaje con un solo emoji elegido al azar entre 😆, 😂, 🤣, 😹 y 🐔. Solo puede haber un combate a la vez por canal.

Se sortea quién ataca primero. Para compensar esa ventaja, quien juega segundo suma **8 puntos de daño al primer golpe que acierta**. Si se lo esquivan, conserva el bono hasta acertar. Es una ventaja de un solo golpe, independiente del nivel y del historial.

Cada rival puede esquivar una vez por pelea. Cada esquiva tiene un 50 % de probabilidad de preparar un contraataque para el próximo turno. Si el contraataque acierta, suma 4 puntos de daño al golpe.

**Eventos especiales.** Si el defensor no esquiva, se hace una tirada para el turno. Puede haber un resbalón (2 %, pierde la acción, máximo uno por atacante), un crítico (5 %, +6 de daño antes de limitarlo a los PV restantes) o una oportunidad de salvación (5 %). Cada defensor puede salvarse una vez por pelea, de una de estas dos formas.

- **Último aliento** evita un KO y deja 1 PV si antes del golpe quedaban al menos 2.
- **Segundo aire** recupera hasta 10 PV si el golpe lo baja de 20 sin dejarlo en cero. Siempre pierde al menos 1 PV. El log muestra el daño neto.

Al producirse un KO hay una tirada adicional de narración, con un 3 % de humillación y un 1 % de remate legendario.

**Rivalidades.** La cartelera muestra la racha desde la segunda victoria consecutiva contra el mismo rival. A las cinco aparece **Paternidad**. Si el otro gana después de cinco o más derrotas, rompe la maldición. El duelo número 50 marca un **Clásico del servidor**. Ganar la revancha tras perder la pelea original da **Venganza**. Los combates con otros rivales no interrumpen la racha.

**Logros y títulos.** Usa `y logros` o `y logros @Martina` para ver los nueve logros y sus requisitos. Cada logro desbloquea un título cosmético para la cartelera y el log. Usa `y titulo equipar Primera sangre`, `y titulo` para consultar el actual o `y titulo quitar` para retirarlo. Cada servidor o conversación privada tiene su propia colección. Se cuentan todas las modalidades del historial. Las victorias con 1 PV, sin daño y por venganza requieren los datos guardados a partir de esta versión.

Los ataques y las esquivas mezclan fantasía con guiños a videojuegos y anime. Si tu rival se quita las pesas de los tobillos, no esperes a que toquen el suelo.

**📄 Currículum Vitae:** cada victoria de un usuario tiene un **5 %** de probabilidad de añadir un CV a su inventario. Cuentan también las revanchas, exhibiciones y victorias contra bots o personajes, aunque no den XP. Los CV se acumulan por servidor o conversación privada. Consulta tu saldo con `y inventario` o `y clase`.

Con al menos un CV, `y clase` ofrece **tres clases al azar** del catálogo disponible para tu cuenta. Si ya tienes clase, verás tres alternativas distintas de la tuya y un cuarto botón para **conservarla**. Confirmar cualquier opción gasta un CV; abrir el selector o dejar que caduque no gasta nada ni cambia la oferta. Solo la cuenta administradora autorizada puede asignar una clase directamente en el servidor: `y clase @Martina Ninja`.

El primer golpe con daño de cada jugador con clase usa una de sus tres técnicas. Los siguientes tienen un 50 % de probabilidad de usar una técnica de clase. No modifica el daño, las esquivas, la XP, las probabilidades de ganar ni tus movimientos personales.

Además de Guerrero, Arquero, Huaso, Mago y Ninja, puedes ser **Boxeador, Sniper, Policía o Sacerdote**. Si prefieres el humor, el catálogo incluye **Mitero**, **Pizzero**, **Cajero de Mc Donald's**, **Joven promesa ya no tan joven**, **Tulamancer**, **Adulto Rata**, **Enano**, **Otaku**, **Votante de Derecha**, **Votante de Izquierda**, **Psicólogo**, **Maestro Pokemon**, **Mecánico**, **Viejo loco**, **Terraplanista** y **Egirl**. Los nombres con espacios no necesitan comillas: `y clase @Martina Viejo loco`.

Guerrero y Arquero usan técnicas de *World of Warcraft*: **Golpe mortal**, **Torbellino** y **Ejecutar** para Guerrero; **Disparo Arcano**, **Multidisparo** y **Disparo explosivo** para Arquero. Ninja usa tres técnicas del equipo 7 de *Naruto*: **Rasenshuriken** de Naruto, **Raikiri** de Kakashi y **Ōkashō** (golpe de la flor de cerezo) de Sakura.

**Miembro de Akatsuki** está reservada a la cuenta `295331863797563402`. Solo a esa cuenta le puede salir en un CV y solo a ella puede asignársela el administrador. Con la clase equipada, todos sus ataques se narran como técnicas de Itachi Uchiha: **Tsukuyomi**, **Amaterasu** o **Yasaka no Magatama**. No se mezclan con ataques comunes ni con movimientos personales; estos últimos se conservan para cuando cambie de clase.

**Signature moves:** escribe `y personalizar` y pulsa **Editar movimientos** para ponerle nombre a tu técnica en un formulario de Discord. Puedes volver a abrirlo para cambiarla. Tienes un movimiento desde el nivel 1; al llegar al nivel 50 en ese servidor o conversación privada puedes añadir un segundo. En cada pelea, tu primer golpe acertado lleva el nombre de uno de tus movimientos, elegido al azar si tienes dos. No cambia el daño ni la XP.

Al terminar, el **cara a cara** muestra cuántas victorias lleva cada rival contra el otro, incluida la pelea que acaba de terminar. Por ejemplo: si Martina iba perdiendo 1–2 y gana, el marcador queda 2–2. Cuenta también las peleas anteriores que ya estén en el historial del mismo servidor (o de esa conversación privada).

Cualquiera que vea la cartelera final puede pulsar **Ver log de combate** para leer los turnos, el daño, los puntos de vida y el resultado. Solo quien pulsa el botón ve la respuesta. Si el registro no cabe en un mensaje, se entrega como archivo de texto.

Si participó al menos una persona, cualquiera de los combatientes humanos puede pulsar **Revancha** durante cinco minutos para repetir el cruce una sola vez. La revancha tiene su propio log, pero no permite pedir otra revancha. Se mantienen las reglas de XP del duelo original: repetir una exhibición no la convierte en un duelo con premio.

`y winrate @Martina` muestra su porcentaje de victorias y cuántas peleas ganó y perdió. Usa `y winrate` para ver tus números o `y winrate "Mago Lunar"` para consultar un personaje. Las menciones identifican cuentas aunque cambien de apodo; los nombres escritos identifican personajes sin distinguir mayúsculas.

Con el rol `admin`, usa `y buff @usuario` o `y nerfear @usuario` (también `/buff` y `/nerfear`). Sin destinatario se elige una persona al azar del servidor. El último efecto reemplaza al anterior y se consume en la próxima pelea del servidor, incluidas las revanchas.

- **Bufo**. Cada golpe que deja al rival en pie tiene un 50 % de probabilidad de dar un golpe extra de 1–2 PV. Respeta Último aliento. Si solo uno tiene bufo, además convierte el 2 % de sus derrotas en victorias.
- **Nerfeo**. Cada intento de ataque tiene un 60 % de probabilidad de fallar con una frase cómica y sin hacer daño.

Cada dos horas puedes usar `y rezar`. De 101 resultados posibles, 6 dan karma y 7 dan el mismo bufo.

El ranking del servidor suma las horas de todos los reinados registrados, incluido el actual. Para campeones antiguos sin fecha de coronación, el contador empieza al consultar el ranking por primera vez.

`y top` (o `y toppeleas`) muestra al campeón del servidor primero con 👑. Si aún no hay campeón, el bot corona a la cuenta humana del servidor con más victorias al consultar el ranking o al terminar la próxima pelea.

La corona está protegida durante **1 hora** desde que se entrega. Puedes pelear mientras tanto: el historial y la XP siguen sus reglas habituales, pero ninguna victoria cuenta para quitar el título. Después de esa hora, **desafía al campeón y gánale dos veces seguidas**, por KO o por huida. Si ganas el primer desafío, puedes pedir **Revancha** para intentar la segunda victoria. Si pierdes tu desafío, pierdes tu avance; si otro retador le gana al campeón, ese retador empieza su propia racha. Las exhibiciones, los desafíos iniciados por el campeón y las peleas contra otros rivales no cuentan. Al ganar la corona recibes el rol `🇨🇱 campeón chileno`.

Los campeones anteriores a esta regla conservan el título. Si no hay fecha de coronación guardada, se les puede desafiar de inmediato; también hacen falta dos victorias para destronarlos.

El ranking muestra solo cuentas humanas de Discord. Los bots y los personajes escritos, incluidos los nombres ingresados por error, no aparecen; sus combates siguen disponibles en `y winrate`. Las demás cuentas humanas aparecen con 🔴, ordenadas por victorias. En privado, 👑 solo marca a quien tenga más victorias. Para entregar el rol en un servidor, el bot necesita **Gestionar roles** y su rol más alto debe estar por encima del de campeón. Si el rol no existe, el bot lo crea.

`y ranking` muestra el karma. Usa `y ranking 2` o `y karma 2` para abrir directamente la segunda página.

Ambos rankings muestran diez puestos por página. Si hay más, usa **Primera**, **Anterior**, **Siguiente** o **Última** debajo del mensaje. Solo quien pidió la lista puede cambiar de página. `y sonidos` usa los mismos controles, con veinte sonidos por página.

Cada victoria anunciada por KO o huida se guarda con su fecha, ganador y perdedor en la colección `bot.deathbattle_history` de MongoDB. Las estadísticas abarcan los canales del mismo servidor; en mensajes privados solo cuentan las peleas de esa conversación. No se incluyen peleas anteriores a la incorporación del historial ni combates interrumpidos antes del resultado.

### Experiencia y niveles

El campo **Clase** de la tarjeta muestra la clase equipada en ese servidor o conversación privada. Si el usuario no tiene una asignada, muestra **Sin clase**.

Usa `y nivel` o `y lvl` para ver tu tarjeta de nivel y cuánto te falta para subir. Para ver la de otra persona, escribe `y lvl @juanito` y selecciona su mención en Discord. La tarjeta del titular del servidor también muestra **👑 Campeón chileno**, junto a su título de nivel. Si desafías a otra persona, quien gane recibe **100 XP**, tanto por KO como por huida. Solo dan XP las primeras tres victorias contra el mismo rival por día UTC. Los duelos con bots, personajes o dos terceros no dan XP; siguen contando para `y winrate` y, si gana una cuenta humana, para sus victorias en `y top`.

La primera victoria válida te lleva al nivel 2. El nivel máximo es **100 · Inmortal**; los títulos no cambian las probabilidades de ganar. El progreso es propio de cada servidor o conversación privada y no incluye victorias previas a la activación de los niveles. Consulta la [curva de XP y los títulos](docs/death-battle-niveles.md).

## Instalación en un VPS con Docker Compose

Configura `.env` en la carpeta del proyecto y limita sus permisos con `chmod 600 .env`. Usa `MONGO_URL` para la URI de MongoDB Atlas; la base del bot se llama `bot`. Autoriza la IP de salida del VPS en la lista de acceso del proyecto de Atlas. No subas `.env` al repositorio.

```
docker compose config --quiet
docker compose up -d --build
```

## Efectos de sonido

### Conexión automática con `ficha`

`y ficha on` activa la conexión automática **en todo el servidor**; `y ficha off` la desactiva. Requiere el permiso **Gestionar servidor**. El ajuste se conserva tras reinicios; sin un ajuste previo, la función sigue activa.

Cuando está activa y una persona con el rol `ficha` entra a voz desde fuera, el bot intenta unirse si no está en otro canal. El comando no cambia los roles de nadie. Apagarlo evita futuras autoconexiones; no expulsa al bot ni deshabilita comandos manuales como `y s hola`.

### Archivos de sonido

La carpeta de efectos de sonido vive en el host y se monta en el contenedor con lectura/escritura, para que el bot pueda descargar efectos nuevos en ejecución. Define en `.env` la ruta del host con `SOUND_EFFECTS_DIR` (por defecto `/home/sound_effects`, la ruta del VPS):

```
SOUND_EFFECTS_DIR=/home/sound_effects
```

`docker-compose.yml` monta esa ruta en el destino fijo `/app/sound_effects` y sobrescribe `SOUND_EFFECTS_DIR` dentro del contenedor con ese destino, de modo que el código del bot siempre ve la misma ruta sin importar dónde esté la carpeta en el host. Si no defines la variable, el despliegue existente del VPS sigue funcionando con `/home/sound_effects`.

## Estado y registros

```
docker compose ps
docker compose logs --tail=50 bot
```

## Despliegue automático

Cada push a `master` dispara `.github/workflows/main.yml`. El VPS omite las revisiones que ya no son la punta de `master`. Antes de reemplazar el contenedor, construye la imagen y comprueba que el bot pueda cargar sus comandos y extensiones sin conectarse a Discord. Si falla esa etapa, el contenedor en servicio sigue corriendo.

Si el contenedor nuevo no arranca o no confirma la conexión a Discord, el script vuelve al último commit confirmado. Reutiliza la imagen anterior cuando está disponible y, si no, intenta reconstruirla. Comprueba que el bot recuperado se conecte; el deploy sigue figurando como **fallido** en Actions. En el primer despliegue no hay una versión confirmada que restaurar. El `.env`, los sonidos y los datos de Atlas quedan fuera del checkout.

El resultado aparece en **GitHub → Actions → Deployment Workflow**. `/var/lib/ybot-deploy/deployed-sha` solo cambia cuando la nueva versión confirma la conexión. Si el rollback tampoco confirma la conexión, revisa `docker compose ps -a` y `docker compose logs --tail=50 bot` en `/opt/ybot` en el VPS.

La clave dedicada de Actions (`YBOT_DEPLOY_KEY`) solo puede invocar `/usr/local/sbin/ybot-deploy`. El script se instala por separado desde `deploy/deploy-master.sh`: un push no reemplaza esa copia de confianza. El host, puerto y clave pública SSH verificada se configuran como variables `YBOT_DEPLOY_HOST`, `YBOT_DEPLOY_PORT` y `YBOT_KNOWN_HOSTS`. Nunca uses la clave SSH personal para el workflow.

Para activar cambios al rollback, instala la copia revisada desde una sesión administrativa del VPS: `sudo install -o root -g root -m 0755 deploy/deploy-master.sh /usr/local/sbin/ybot-deploy`.

### Equipamiento de Death Battle

En servidores, usa `y equipo` o `/equipo` para consultar el catálogo, tus copias,
durabilidad y colección (también permite inspeccionar a otro miembro).
`y equipar mangas` o `/equipar mangas` selecciona un único objeto;
`equipar ninguno` lo quita. Se reciben cuatro copias iniciales, una de
cada objeto: mangas, bat, protector y guantes. Los objetos agotados
permanecen desbloqueados en la colección; no se reparan ni transfieren.

`y duelo @rival` o `/duelo` solicita aceptación al rival durante 60 segundos.
Solo este modo activa el equipo, consume un uso por combate completado y
permite loot. `pelea` conserva sus reglas y disputa de la corona; el duelo
consentido se registra en el historial y da XP habitual, pero no cambia el
campeonato y no tiene revancha automática. Buffs y nerfeos excluyen el
equipo de ambos jugadores, sin gastar durabilidad. Se bloquean combates
simultáneos de un participante en el mismo servidor.

Cada jugador con al menos siete días en el servidor tiene hasta tres
oportunidades de loot en una ventana móvil de 24 horas, máximo una por rival.
Ambos deben cumplir la antigüedad. Cada oportunidad, gane o pierda, tiene
25% de probabilidad de encontrar una copia aleatoria del catálogo (máximo
cinco copias por objeto). El Tiburón de peluche añade 1–5 XP en una
oportunidad elegible, al ganador o perdedor. El catálogo y los efectos
se definen en `deathbattle_equipment.py` y `deathbattle.py`.

El inventario se guarda por servidor y cuenta en `bot.deathbattle_equipment`.
Los duelos usan transacciones de MongoDB (Atlas o replica set con soporte
de transacciones) para registrar el historial, gastar durabilidad y acreditar
loot/XP una sola vez. Los resultados incluyen la versión del balance y
el equipo activo. No se necesita migrar los perfiles existentes.
