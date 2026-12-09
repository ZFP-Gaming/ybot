# Niveles de Death Battle

El nivel cuenta la trayectoria de una persona en la arena, no sus probabilidades de ganar. Un debutante puede derrotar a una leyenda: ambos siguen empezando con 100 PV y mantienen las mismas reglas de daño, esquiva y huida.

## Qué victoria da experiencia

- **100 XP al ganador** de un duelo terminado por KO o por huida. El perdedor no gana ni pierde XP. Un combate interrumpido no reparte nada.
- Para repartir XP, ambos combatientes deben ser cuentas humanas distintas y quien inició el duelo debe ser uno de ellos. El ganador cobra tanto si lanzó el desafío como si lo recibió. Los duelos con bots, personajes escritos o dos terceros siguen siendo exhibiciones: cuentan para las estadísticas habituales, pero no para el nivel.
- Las primeras **tres victorias contra la misma cuenta por día UTC** dan XP completa; desde la cuarta, el resultado sigue contando para el historial pero da 0 XP. El límite es por ganador, rival y ámbito: cambiar de canal dentro del servidor no lo reinicia. El mensaje de resultado explica cuándo se alcanzó el límite.
- El progreso pertenece al ID de la cuenta en ese servidor, no al apodo ni al canal. En privado queda separado por conversación, igual que el historial. Cada combate registrado puede acreditar XP una sola vez, incluso si se reintenta el guardado.
- Se empieza en nivel 1 con 0 XP al activar la función. No se recalculan duelos anteriores ni se modifican `y top`, `y winrate` o el karma.

## Curva del nivel 1 al 100

Pasar del nivel `L` al siguiente cuesta **`100 + 5 × (L − 1)` XP**, para `1 ≤ L < 100`. La primera victoria válida sube al nivel 2; después, cada escalón cuesta solo 5 XP más que el anterior. El excedente pasa al nivel siguiente. Del 99 al 100 se necesitan 590 XP.

| Nivel alcanzado | Título desde ese nivel | XP acumulada mínima | Victorias válidas desde cero |
|---:|---|---:|---:|
| 1 | Aspirante | 0 | 0 |
| 2 | Aspirante | 100 | 1 |
| 10 | Duelista | 1.080 | 11 |
| 25 | Veterano de la arena | 3.780 | 38 |
| 50 | Maestro de la arena | 10.780 | 108 |
| 75 | Leyenda | 20.905 | 210 |
| 100 | Inmortal | 34.155 | 342 |

Los títulos son cosméticos y se conservan hasta desbloquear el siguiente. En nivel 100 la XP se detiene en 34.155 (la última victoria acredita solo lo que falte); las victorias y derrotas se siguen registrando sin límite.

## Qué ve el jugador

La recompensa va en el mensaje final del combate, no en otro mensaje por turno. Por ejemplo, en la victoria número 11:

> 🏆 Martina ganó por KO. +100 XP · ¡Nivel 10: Duelista!
>
> 20/145 XP para el nivel 11.

`y nivel` consulta el progreso propio y `y nivel @Martina` el de otra cuenta: nivel, título, XP del tramo y cuánto falta. Al llegar a 100 se muestra «Inmortal · Nivel máximo», sin barra vacía ni promesa de nivel 101.
