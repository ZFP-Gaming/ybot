# -*- coding: utf-8 -*-
"""Motor puro de DeathBattle: simulación por turnos hasta KO o huida.

Sin dependencias externas. API pública:
    MAX_HP, simulate_battle(rng=None) -> iterable de turnos.

Cada turno expone:
    attacker (0/1), hp (tupla de vida restante por índice),
    damage (daño efectivo, exactamente igual a la vida perdida)
    defender_fled (indica si el defensor huyó tras el golpe)
    y narrate(names) -> frase breve en español.
"""

import random

MAX_HP = 100
_COUNTER_BONUS = 4
_FLEE_CHANCE = 0.01

# (plantilla, daño_min, daño_max) — todas ofensivas, incl. objetos.
_ACTIONS = [
    ("{a} lanza un rayo arcano contra {d}", 12, 22),
    ("{a} golpea a {d} con su espada rúnica", 10, 20),
    ("{a} invoca un dragón de fuego que abrasa a {d}", 18, 28),
    ("{a} arroja una daga envenenada a {d}", 8, 16),
    ("{a} conjura una tormenta de hielo sobre {d}", 14, 24),
    ("{a} embiste a {d} con su escudo de mithril", 9, 17),
    ("{a} maldice a {d} con un hechizo oscuro", 11, 21),
    ("{a} dispara una flecha élfica a {d}", 10, 18),
    ("{a} lanza una bomba de fuego a {d}", 13, 23),
    ("{a} lanza un frasco de ácido alquímico a {d}", 15, 25),
    ("{a} golpea a {d} con un martillo encantado", 12, 21),
]
_DODGES = [
    "{a} lanza un rayo arcano, pero {d} lo esquiva ágilmente",
    "{a} ataca con su espada rúnica, pero {d} se aparta a tiempo",
    "{a} lanza un frasco de ácido, pero {d} lo evita con un salto",
]


class Turn:
    """Un turno de combate."""

    __slots__ = ("attacker", "hp", "damage", "_text", "defender_fled")

    def __init__(self, attacker, hp, damage, text, *, defender_fled=False):
        self.attacker = attacker
        self.hp = tuple(hp)
        self.damage = damage
        self._text = text
        self.defender_fled = defender_fled

    def narrate(self, names):
        """Devuelve una frase breve en español con nombres, acción y daño."""
        a, d = names[self.attacker], names[1 - self.attacker]
        base = self._text.format(a=a, d=d)
        if self.damage == 0:
            return base + " (sin daño)"
        hit = "{} ({} pv de daño)".format(base, self.damage)
        if self.defender_fled:
            return f"{hit}. ¡{d} huye de la arena!"
        return hit


def _pick(rng, seq):
    return seq[rng.randrange(len(seq))]


def simulate_battle(rng=None):
    """Simula una batalla alternando turnos hasta KO o huida.

    rng: generador con .randrange/.random (compatible con random.Random).
    Cada luchador puede esquivar como máximo una vez y, al hacerlo, puede preparar un contraataque.
    """
    if rng is None:
        rng = random
    hp = [MAX_HP, MAX_HP]
    dodged = [False, False]  # esquiva usada por luchador
    counterattack = False
    current = rng.randrange(2)  # iniciativa aleatoria
    while hp[0] > 0 and hp[1] > 0:
        attacker = current
        defender = 1 - current
        evaded = not dodged[defender] and rng.random() < 0.15
        next_counterattack = evaded and rng.random() < 0.5
        if evaded:
            # Esquiva (una sola vez por luchador).
            dodged[defender] = True
            damage = 0
            text = _pick(rng, _DODGES)
            if next_counterattack:
                text += ". {d} prepara un contraataque"
        else:
            # Acción ofensiva: daño efectivo = vida perdida, sin overkill.
            text, lo, hi = _pick(rng, _ACTIONS)
            bonus = _COUNTER_BONUS if counterattack else 0
            damage = min(rng.randrange(lo, hi + 1) + bonus, hp[defender])
            hp[defender] -= damage
        if counterattack:
            text = "¡Contraataque! " + text
        defender_fled = not evaded and 0 < hp[defender] <= 10 and rng.random() < _FLEE_CHANCE
        yield Turn(attacker, hp, damage, text, defender_fled=defender_fled)
        if defender_fled:
            return
        counterattack = next_counterattack
        current = defender
