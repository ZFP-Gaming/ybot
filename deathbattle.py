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
import secrets

MAX_HP = 100
_COUNTER_BONUS = 4
# Ventaja de reacción: el luchador que NO abrió golpea con +8 PV en su
# primera acción ofensiva. Compensa el turno extra del que abre y deja
# P(gana quien abre) ≈ 50% (calibrado por simulación, 49-51%).
_REACT_BONUS = 8
_FLEE_CHANCE = 0.01
# Textos compartidos entre simulación y narración.
_PREPARE_SUFFIX = ". {d} prepara un contraataque"
_CLASS_MOVE_HIT = "{a} usa {move} contra {d}"
_CLASS_MOVE_DODGE = "{a} usa {move} contra {d}, pero {d} lo esquiva"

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
    # Counter-Strike
    ("{a} sorprende a {d} con un no-scope de AWP en Dust II", 18, 28),
    ("{a} encadena tres saltos y le da a {d} con la Zeus x27", 10, 18),
    ("{a} le cobra a {d} el peaje de Banana con las Berettas dobles", 9, 17),
    # Valorant
    ("{a} falla cuatro cuchillas en el aire; la quinta encuentra a {d}", 13, 23),
    ("El bot de {a} pita y le estalla a {d} en los pies", 10, 20),
    ("{d} planta la Spike. {a} le planta un Golpe Orbital", 16, 26),
    # Dota 2
    ("{a} tira el gancho a ciegas y saca a {d} del foso de Roshan", 12, 22),
    ("Cae el último creep. {a} le suelta el Omnislash a {d}", 15, 25),
    ("{a} le chamusca la capa a {d} con una Laguna Blade", 14, 24),
    # GTA
    ("{a} aterriza con la BMX encima de {d}", 8, 16),
    ("{a} rebota en su lowrider y manda a volar a {d}", 11, 21),
    ("{a} le arruina a {d} la entrega de Pizza Boy con un pizzazo", 9, 17),
    # Naruto
    ("{d} tumba dos clones de {a} y se come el Rasengan", 14, 24),
    ("{a} mueve su sombra y {d} mete la cara en el ramen", 9, 17),
    ("{a} suelta las pesas y patea a {d} antes de que caigan", 12, 22),
    ("{a} ahoga a {d} en una tormenta de papeles de Konan", 10, 20),
    ("{a} despliega el Shinra Tensei y {d} sale volando por los aires", 18, 28),
    ("{a} le lanza un Amaterasu a {d}; las llamas negras no se apagan", 14, 24),
    ("{a} atrapa a {d} dentro de su Susanoo y lo aprieta", 16, 26),
    # Dragon Ball
    ("{a} amaga y le lanza a {d} un Kamehameha por la espalda", 16, 26),
    ("{d} esquiva el disco de {a}. A la vuelta, no", 12, 22),
    ("{d} saluda al fantasmita de {a}. ¡Bum!", 8, 16),
]
_DODGES = [
    "{a} lanza un rayo arcano, pero {d} lo esquiva ágilmente",
    "{a} ataca con su espada rúnica, pero {d} se aparta a tiempo",
    "{a} lanza un frasco de ácido, pero {d} lo evita con un salto",
    "{a} asoma con la AWP, pero {d} ya cruzó las puertas de Dust II",
    "{d} esquiva el bot de {a} con un dash",
    "{d} esquiva el gancho de {a}; el creep no",
    "{a} derrapa en Grove Street; {d} escapa en tren",
]


_NERF_MISSES = (
    "{a} intenta atacar, pero se enreda con su propia capa",
    "{a} golpea al aire. El aire pide revancha",
    "{a} grita el nombre de su técnica y se queda sin aliento",
    "{a} busca el botón de ataque y abre el inventario",
)


class Turn:
    """Un turno de combate."""

    __slots__ = ("attacker", "hp", "damage", "_text", "defender_fled", "event")
    _COUNTER_PREFIX = "¡Contraataque! "

    def __init__(self, attacker, hp, damage, text, *, defender_fled=False, event=""):
        self.event = event
        self.attacker = attacker
        self.hp = tuple(hp)
        self.damage = damage
        self._text = text
        self.defender_fled = defender_fled

    def narrate(self, names, class_moves=(), *, exclusive=False):
        """Devuelve una frase breve en español con nombres, acción y daño.

        En la mitad de los golpes con daño se usa una técnica de clase.
        El sorteo cosmético es independiente de la simulación.

        exclusive=True: si class_moves no está vacío, TODO el turno se narra
        con class_moves (sorteo secrets.randbelow(len(class_moves))), también
        las esquivas ('{a} usa {move} contra {d}, pero {d} lo esquiva'),
        preservando contraataque, preparación de contraataque, daño y huida.
        """
        a, d = names[self.attacker], names[1 - self.attacker]
        counter = self._text.startswith(self._COUNTER_PREFIX)
        prep = self._text.endswith(_PREPARE_SUFFIX)
        base = None
        if self.event == "Nerfeo":
            return "🔻 " + self._text.format(a=a) + " (sin daño)"
        if self.event == "Bong de Flip":
            return "🌿 " + self._text.format(a=a) + " (sin daño)"
        if self.event == "Resbalón":
            attempt = f"{a} tropieza ante {d}"
            if exclusive and class_moves:
                move = class_moves[secrets.randbelow(len(class_moves))]
                attempt = f"{a} usa {move} contra {d}, pero tropieza"
            return ("¡Contraataque! " if counter else "") + f"🍌 ¡Resbalón! {attempt} (sin daño)"
        if self.damage == 0 and "poder del manga" in self._text:
            return self._text.format(a=a, d=d) + " (sin daño)"
        if exclusive and class_moves:
            move = class_moves[secrets.randbelow(len(class_moves))]
            if self.damage == 0:
                base = _CLASS_MOVE_DODGE.format(a=a, d=d, move=move)
                if prep:
                    base += _PREPARE_SUFFIX.format(d=d)
            else:
                base = _CLASS_MOVE_HIT.format(a=a, d=d, move=move)
            if counter:
                base = self._COUNTER_PREFIX + base
        elif class_moves and self.damage > 0:
            k = secrets.randbelow(2 * len(class_moves))
            if k < len(class_moves):
                prefix = self._COUNTER_PREFIX if counter else ""
                base = prefix + _CLASS_MOVE_HIT.format(
                    a=a, d=d, move=class_moves[k])
        if base is None:
            base = self._text.format(a=a, d=d)
        if self.damage == 0:
            return base + " (sin daño)"
        hit = "{} ({} pv de daño)".format(base, self.damage)
        if self.event:
            hit += f" · {self.event.format(d=d)}"
        if self.defender_fled:
            return f"{hit}. ¡{d} huye de la arena!"
        return hit


def _pick(rng, seq):
    return seq[rng.randrange(len(seq))]


def starting_hp(gear=None):
    gear = gear or {}
    return tuple(MAX_HP + (2 if gear.get(i) == 'wrx' else 0) for i in range(2))


def simulate_battle(rng=None, *, effects=None, gear=None):
    """Simula una batalla alternando turnos hasta KO o huida.

    rng: generador con .randrange/.random (compatible con random.Random).
    Cada luchador puede esquivar como máximo una vez y, al hacerlo, puede preparar un contraataque.
    El luchador que no abrió obtiene un bonus único de daño (_REACT_BONUS) en su
    primera acción ofensiva, para compensar la ventaja de iniciativa.
    """
    if rng is None:
        rng = random
    effects = effects or {}
    # Buffs y nerfeos excluyen el equipamiento para los dos rivales.
    gear = {} if effects else (gear or {})
    hp = list(starting_hp(gear))
    gear_used = [False, False]
    gear_hits = [0, 0]
    armor = [2 if gear.get(i) == 'metal' else 0 for i in range(2)]
    dodged = [False, False]  # esquiva usada por luchador
    saved = [False, False]
    slipped = [False, False]
    counterattack = False
    current = rng.randrange(2)  # iniciativa aleatoria
    reactor = 1 - current  # el que reacciona al primer golpe
    react_bonus_used = False
    while hp[0] > 0 and hp[1] > 0:
        attacker = current
        defender = 1 - current
        effect = effects.get(attacker)
        if effect == "nerf" and rng.random() < 0.60:
            yield Turn(attacker, hp, 0, _pick(rng, _NERF_MISSES), event="Nerfeo")
            counterattack = False
            current = defender
            continue
        weapon = gear.get(attacker)
        defense = gear.get(defender)
        if weapon == 'bong' and rng.random() < 0.16:
            yield Turn(attacker, hp, 0, "{a} se queda pegado mirando el horizonte y olvida atacar",
                       event="Bong de Flip")
            counterattack = False
            current = defender
            continue
        evaded = not dodged[defender] and rng.random() < (0.19 if defense == 'mangas' else 0.15)
        next_counterattack = evaded and rng.random() < 0.5
        saved_this_turn = False
        event = ""
        roll = None if evaded else rng.random()
        if evaded:
            # Esquiva (una sola vez por luchador).
            dodged[defender] = True
            damage = 0
            text = _pick(rng, _DODGES)
            if defense == 'mangas':
                text = "{d} anticipa el ataque de {a} gracias al poder del manga"
            if next_counterattack:
                text += _PREPARE_SUFFIX
        elif roll < 0.02 and not slipped[attacker]:
            slipped[attacker] = True
            damage, text, event = 0, "", "Resbalón"
        else:
            # Acción ofensiva: daño efectivo = vida perdida, sin overkill.
            text, lo, hi = _pick(rng, _ACTIONS)
            bonus = _COUNTER_BONUS if counterattack else 0
            if not react_bonus_used and attacker == reactor:
                bonus += _REACT_BONUS
                react_bonus_used = True
            raw = rng.randrange(lo, hi + 1) + bonus
            if 0.02 <= roll < 0.07:
                raw += 6
                event = "💥 ¡Golpe crítico! (+6 PV de daño)"
            gear_hits[attacker] += 1
            gear_event = ""
            if weapon == 'bong':
                raw += 4
                gear_event = "🌿 Bong de Flip (+4 PV)"
            elif weapon == 'bat' and gear_hits[attacker] == 3:
                raw += 3
                gear_event = "🏏 ¡Pausobatazo! (+3 PV)"
            elif weapon == 'gloves' and not gear_used[attacker] and 0.02 <= roll < 0.07:
                raw += 7
                gear_used[attacker] = True
                gear_event = "🥊 ¡Invezzil Special! (+7 PV extra)"
            elif weapon == 'wrench' and counterattack and not gear_used[attacker]:
                raw += 8
                gear_used[attacker] = True
                gear_event = "🔧 Le ajusta las tuercas al rival (+8 PV)"
            defense_event = ""
            if defense == 'protector' and raw >= 25 and not gear_used[defender]:
                raw -= 4
                gear_used[defender] = True
                defense_event = "🛡️ El protector salvó las joyas familiares (-4 PV)"
            elif defense == 'metal' and armor[defender]:
                reduction = min(2, raw - 1)
                raw -= reduction
                armor[defender] -= 1
                defense_event = f"⚙️ La armadura aguanta el impacto (-{reduction} PV)"
            remaining = hp[defender] - raw
            if not saved[defender] and 0.07 <= roll < 0.12:
                if remaining <= 0 and hp[defender] > 1:
                    raw = hp[defender] - 1
                    event = "🛡️ ¡Último aliento! {d} resiste con 1 PV"
                elif 0 < remaining < 20 <= hp[defender]:
                    recovery = min(10, raw - 1)
                    raw -= recovery
                    event = "💚 Segundo aire de {d} (recupera %d PV, daño neto)" % recovery
                saved_this_turn = saved[defender] = bool(event)
            # El golpe extra no anula Último aliento ni golpea tras un KO.
            remaining = hp[defender] - raw
            if (effect == "buff" and remaining > 0 and not (saved_this_turn and remaining == 1)
                    and rng.random() < 0.5):
                extra = min(remaining, rng.randrange(1, 3))
                raw += extra
                event = " · ".join(filter(None, (event, f"✨ Golpe extra (+{extra} PV incluidos)")))
            event = " · ".join(filter(None, (event, gear_event, defense_event)))
            damage = min(raw, hp[defender])
            hp[defender] -= damage
        if counterattack:
            text = "¡Contraataque! " + text
        defender_fled = damage > 0 and not saved_this_turn and 0 < hp[defender] <= 10 and rng.random() < _FLEE_CHANCE
        if hp[defender] == 0:
            finish = rng.random()
            if finish < 0.04:
                ending = ("🌠 ¡Remate legendario! El estadio entero queda en silencio."
                          if finish < 0.01 else "🤡 ¡Humillación! {d} sale en el resumen de bloopers.")
                event = " · ".join(filter(None, (event, ending)))
        yield Turn(attacker, hp, damage, text, defender_fled=defender_fled, event=event)
        if defender_fled:
            return
        counterattack = next_counterattack
        current = defender


def battle_with_effects(effects):
    """Conserva la conversión del 2 % de derrotas si hay un solo bufo."""
    turns = list(simulate_battle(effects=effects))
    buffed = [i for i, effect in effects.items() if effect == "buff"]
    if len(buffed) == 1 and turns[-1].attacker != buffed[0] and secrets.randbelow(100) < 2:
        # Intercambiar luchadores asignaría los golpes extra y fallos al rival.
        while turns[-1].attacker != buffed[0]:
            turns = list(simulate_battle(effects=effects))
    return turns
