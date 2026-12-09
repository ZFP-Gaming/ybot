# -*- coding: utf-8 -*-
"""Progresión de niveles de Death Battle (lógica pura, sin dependencias).

Curva y títulos según docs/death-battle-niveles.md:
    - El primer salto cuesta 100 XP; el coste sube de 5 en 5 hasta llegar
      a Duelista (nivel 10) y de 45 en 45 a partir de ahí.
    - Nivel 1 con 0 XP; el excedente arrastra al nivel siguiente.
    - En nivel 100 la XP se satura en MAX_XP y no hay coste siguiente.

API pública:
    MAX_XP, WIN_XP, DAILY_WINS, progress(xp) -> LevelProgress
"""

from bisect import bisect_right
from collections import namedtuple

WIN_XP = 100
DAILY_WINS = 3
MAX_LEVEL = 100

_STEP_COSTS = tuple(
    100 + 5 * (level - 1) + 40 * max(0, level - 9)
    for level in range(1, MAX_LEVEL)
)

# XP acumulada mínima para alcanzar cada nivel 1..100 (índice 0 = nivel 1).
_THRESHOLDS = tuple(
    sum(_STEP_COSTS[:steps]) for steps in range(MAX_LEVEL)
)

# Última entrada: XP total para alcanzar el nivel 100.
MAX_XP = _THRESHOLDS[-1]

# Nivel mínimo a partir del que aplica cada título (orden ascendente).
_TITLES = (
    (1, "Aspirante"),
    (10, "Duelista"),
    (25, "Veterano de la arena"),
    (50, "Maestro de la arena"),
    (75, "Leyenda"),
    (100, "Inmortal"),
)

LevelProgress = namedtuple(
    "LevelProgress", "level title xp in_level next_cost"
)


_TITLE_LEVELS = tuple(min_level for min_level, _ in _TITLES)
_TITLE_NAMES = tuple(name for _, name in _TITLES)


def progress(xp):
    """Progreso de una cuenta con `xp` acumulada.

    Devuelve LevelProgress(level, title, xp, in_level, next_cost):
        level       — nivel actual (1..100).
        title       — título cosmético del nivel actual.
        xp          — XP acumulada saturada en MAX_XP.
        in_level    — XP ya ganada dentro del tramo actual.
        next_cost   — XP que falta para el nivel siguiente, None en el tope.
    """
    if xp < 0:
        raise ValueError("la XP no puede ser negativa")
    xp = min(xp, MAX_XP)
    level = bisect_right(_THRESHOLDS, xp)
    base = _THRESHOLDS[level - 1]
    in_level = xp - base
    next_cost = None
    if level < MAX_LEVEL:
        next_cost = _STEP_COSTS[level - 1] - in_level
    title = _TITLE_NAMES[bisect_right(_TITLE_LEVELS, level) - 1]
    return LevelProgress(level, title, xp, in_level, next_cost)
