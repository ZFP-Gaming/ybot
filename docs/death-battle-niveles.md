# Niveles de Death Battle

El nivel cuenta la trayectoria de una persona en la arena, no sus probabilidades de ganar. Un debutante puede derrotar a una leyenda: ambos siguen empezando con 100 PV y mantienen las mismas reglas de daño, esquiva y huida.

## Qué victoria da experiencia

- **100 XP al ganador** de un duelo terminado por KO o por huida. El perdedor no gana ni pierde XP. Un combate interrumpido no reparte nada.
- Para repartir XP, ambos combatientes deben ser cuentas humanas distintas y quien inició el duelo debe ser uno de ellos. El ganador cobra tanto si lanzó el desafío como si lo recibió. Los duelos con bots, personajes escritos o dos terceros siguen siendo exhibiciones: cuentan para las estadísticas habituales, pero no para el nivel.
- Las primeras **tres victorias contra la misma cuenta por día UTC** dan XP completa; desde la cuarta, el resultado sigue contando para el historial pero da 0 XP. El límite es por ganador, rival y ámbito: cambiar de canal dentro del servidor no lo reinicia. El mensaje de resultado explica cuándo se alcanzó el límite.
- Cada pelea iniciada con `y pelea` admite **como máximo una revancha**. Sólo los participantes humanos pueden pedirla. Al terminar la revancha se puede consultar su log, pero para volver a pelear hay que usar el comando.
- La revancha actualiza el cara a cara, pero no reinicia el cupo de XP. Si la pelea original era una exhibición, la revancha también lo es.
- El progreso pertenece al ID de la cuenta en ese servidor, no al apodo ni al canal. En privado queda separado por conversación, igual que el historial. Cada combate registrado puede acreditar XP una sola vez, incluso si se reintenta el guardado.
- Se empieza en nivel 1 con 0 XP al activar la función. No se recalculan duelos anteriores ni se modifican `y top`, `y winrate` o el karma.

## Curva del nivel 1 al 100

La primera victoria válida sube al nivel 2. Hasta llegar a Duelista (nivel 10), cada salto cuesta 5 XP más que el anterior. A partir del salto 10 → 11, el coste aumenta de 45 en 45: ese salto cuesta 185 XP y el último, del 99 al 100, cuesta 4.190 XP. El excedente pasa al nivel siguiente.

Para `1 ≤ L < 100`, el coste de pasar del nivel `L` al siguiente es `100 + 5 × (L − 1) + 40 × máx(0, L − 9)` XP.

| Nivel alcanzado | Título desde ese nivel | XP acumulada mínima | Victorias válidas desde cero |
|---:|---|---:|---:|
| 1 | Aspirante | 0 | 0 |
| 2 | Aspirante | 100 | 1 |
| 10 | Duelista | 1.080 | 11 |
| 25 | Veterano de la arena | 8.580 | 86 |
| 50 | Maestro de la arena | 43.580 | 436 |
| 75 | Leyenda | 106.705 | 1.068 |
| 100 | Inmortal | 197.955 | 1.980 |

Los títulos son cosméticos y se conservan hasta desbloquear el siguiente. En nivel 100 la XP se detiene en 197.955 (la última victoria acredita solo lo que falte); las victorias y derrotas se siguen registrando sin límite.

## Qué ve el jugador

La recompensa va en el mensaje final del combate, no en otro mensaje por turno. Por ejemplo, en la victoria número 11:

> 🏆 Martina ganó por KO. +100 XP · ¡Nivel 10: Duelista!
>
> 20/185 XP para el nivel 11.

Al llegar al nivel 50, el mensaje también avisa que ya puedes nombrar tu segundo *signature move* con `y personalizar`. El primero está disponible incluso antes de tu primera pelea; ninguno modifica el daño.

`y nivel` y su alias `y lvl` muestran tu tarjeta con nivel, título, XP total y una barra de progreso hasta el siguiente nivel. Para ver la tarjeta de otra cuenta, usa `y lvl @juanito` o `y nivel @juanito` seleccionando la mención en Discord. La tarjeta del campeón vigente del servidor también lleva la insignia **👑 Campeón chileno**; esta no reemplaza el título de nivel ni aparece en privado. Al llegar a 100 se muestra el título Inmortal y se indica que es el nivel máximo, sin barra vacía ni promesa de nivel 101.
