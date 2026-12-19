# -*- coding: utf-8 -*-
"""Tests de invariantes del motor DeathBattle (daño exacto, KO real)."""

import random
import unittest
from unittest.mock import Mock, patch

from deathbattle import (MAX_HP, _ACTIONS, _DODGES, Turn, simulate_battle)


class TestEfectos(unittest.TestCase):
    def test_golpe_extra(self):
        for roll, extra in [(0.49, 1), (0.49, 2), (0.50, 0)]:
            rng = Mock()
            rng.randrange.side_effect = [0, 0, 12, extra]
            rng.random.side_effect = [0.9, 0.9, roll]
            turn = next(simulate_battle(rng, effects={0: 'buff'}))
            self.assertEqual(turn.damage, 12 + extra)
            self.assertEqual(turn.hp, (100, 88 - extra))
            self.assertEqual('Golpe extra' in turn.event, bool(extra))

    def test_nerfeo_reemplaza_incluso_tecnica_exclusiva(self):
        rng = Mock()
        rng.randrange.side_effect = [0, 0, 0, 12]
        rng.random.side_effect = [0.599, 0.6, 0.9, 0.9]
        battle = simulate_battle(rng, effects={0: 'nerf', 1: 'nerf'})
        miss = next(battle)
        self.assertEqual(miss.hp, (100, 100))
        self.assertEqual(miss.damage, 0)
        self.assertIn('su propia capa', miss.narrate(['A', 'B'], ['Técnica'], exclusive=True))
        self.assertGreater(next(battle).damage, 0)

    def test_segunda_oportunidad_conserva_efectos(self):
        from deathbattle import battle_with_effects
        effects = {0: 'buff', 1: 'nerf'}
        loss = [Turn(1, (0, 1), 1, '')]
        win = [Turn(0, (1, 0), 1, '')]
        for roll in (1, 2):
            with patch('deathbattle.simulate_battle', side_effect=[loss, win]) as sim, patch(
                    'deathbattle.secrets.randbelow', return_value=roll):
                self.assertEqual(battle_with_effects(effects), win if roll == 1 else loss)
                sim.assert_called_with(effects=effects)


class TestCatalogo(unittest.TestCase):
    def test_plantillas_breves_con_ambos_rivales(self):
        # Se mide la plantilla, no los nombres de Discord ni el sufijo de daño.
        for texto in [accion[0] for accion in _ACTIONS] + _DODGES:
            with self.subTest(texto=texto):
                self.assertLessEqual(len(texto), 65)
                frase = texto.format(a="Aldric", d="Vex")
                self.assertIn("Aldric", frase)
                self.assertIn("Vex", frase)


class TestInvariantes(unittest.TestCase):
    def _run(self, seed):
        return list(simulate_battle(random.Random(seed)))

    def test_max_hp_constante(self):
        self.assertEqual(MAX_HP, 100)

    def test_termina_en_ko_o_huida(self):
        for seed in range(50):
            turns = self._run(seed)
            self.assertTrue(turns)
            final = turns[-1]
            defensor = 1 - final.attacker
            if final.defender_fled:
                self.assertIn(final.hp[defensor], range(1, 11))
            else:
                self.assertEqual(final.hp[defensor], 0)
            self.assertFalse(any(t.defender_fled for t in turns[:-1]))

    def test_huida_segun_vida_restante_y_tirada(self):
        for hp, tirada, huye in [(11, 0.0, False), (10, 0.009, True),
                                 (10, 0.01, False), (1, 0.0, True), (0, 0.0, False)]:
            with self.subTest(hp=hp, tirada=tirada), patch('deathbattle.MAX_HP', hp + 18):
                rng = Mock()
                rng.randrange.side_effect = [1, 0, 18]  # B golpea a A por 18 PV.
                rng.random.side_effect = [0.9, 0.9, tirada]
                battle = simulate_battle(rng)
                turn = next(battle)
                self.assertEqual(turn.hp[0], hp)
                self.assertEqual(turn.defender_fled, huye)
                if huye:
                    self.assertIn('A huye', turn.narrate(('A', 'B')))
                if huye or hp == 0:
                    self.assertIsNone(next(battle, None))

    def test_dano_igual_vida_perdida(self):
        """Diferencia exacta de PV en todos los turnos, incl. esquiva y final."""
        for seed in range(50):
            turns = self._run(seed)
            prev_hp = (MAX_HP, MAX_HP)
            for i, t in enumerate(turns):
                atk, dfn = t.attacker, 1 - t.attacker
                perdida = prev_hp[dfn] - t.hp[dfn]
                self.assertEqual(t.damage, perdida,
                                 "seed %d turno %d: daño != vida perdida"
                                 % (seed, i))
                self.assertEqual(t.hp[atk], prev_hp[atk],
                                 "el atacante no debe perder vida (seed %d)"
                                 % seed)
                self.assertGreaterEqual(t.damage, 0)
                prev_hp = t.hp

    def test_alternancia_hasta_ko(self):
        for seed in range(30):
            turns = self._run(seed)
            for prev, cur in zip(turns, turns[1:]):
                self.assertNotEqual(prev.attacker, cur.attacker)

    def test_esquiva_max_una_por_luchador(self):
        for seed in range(50):
            turns = self._run(seed)
            for luchador in (0, 1):
                esquivas = sum(1 for t in turns
                               if t.attacker == 1 - luchador and t.damage == 0 and t.event != "Resbalón")
                self.assertLessEqual(esquivas, 1,
                                     "seed %d: luchador %d esquivó %d veces"
                                     % (seed, luchador, esquivas))

    def test_dano_real_y_ganadores_variados(self):
        ganadores = set()
        for seed in range(50):
            turns = self._run(seed)
            self.assertGreater(sum(t.damage for t in turns), 0)
            hp = turns[-1].hp
            if hp[0] <= 0 < hp[1]:
                ganadores.add(1)
            elif hp[1] <= 0 < hp[0]:
                ganadores.add(0)
        self.assertEqual(ganadores, {0, 1})

    def test_contraataque_tras_esquivar_dura_un_turno_y_puede_esquivarse(self):
        names = ("Aldric", "Vex")
        # Tras cada esquiva se sortea si el defensor prepara un contraataque.
        # El reactor (B, que no abrió) suma +8 PV en su primera acción ofensiva.
        for tiradas, danos, turnos_con_anuncio in [
            ([0.0, 0.49, 0.9, 0.9], [0, 24, 12, 12], [1, 2]),
            ([0.0, 0.50, 0.9, 0.9], [0, 20, 12, 12], []),
            ([0.0, 0.49, 0.0, 0.49], [0, 0, 16, 20], [1, 2, 3]),
            ([0.0, 0.49, 0.0, 0.50], [0, 0, 12, 20], [1, 2]),
        ]:
            with self.subTest(tiradas=tiradas):
                rng = Mock()
                rng.random.side_effect = [*tiradas, 0.9, 0.9, 0.9]
                # Elige siempre el primer ataque y su daño mínimo (12 PV).
                rng.randrange.side_effect = lambda start, stop=None: 0 if stop is None else start
                battle = simulate_battle(rng)
                turns = [next(battle) for _ in danos]
                self.assertEqual([turn.damage for turn in turns], danos)
                anuncios = [i for i, turn in enumerate(turns, 1)
                            if "contraataque" in turn.narrate(names).lower()]
                self.assertEqual(anuncios, turnos_con_anuncio)

    def test_duracion_acotada(self):
        """Sin duelos larguísimos: mínimo 8 de daño por acción lo acota."""
        for seed in range(50):
            turns = self._run(seed)
            self.assertLessEqual(len(turns), 30,
                                 "seed %d: %d turnos es demasiado largo"
                                 % (seed, len(turns)))

    def test_narrate_espanol(self):
        names = ("Aldric", "Vex")
        for seed in range(10):
            for t in self._run(seed):
                frase = t.narrate(names)
                self.assertIn(names[t.attacker], frase)
                if t.damage > 0:
                    self.assertIn(str(t.damage), frase)
                    self.assertIn("daño", frase)
                else:
                    self.assertIn("sin daño", frase)

    def test_reproducible_con_mismo_seed(self):
        a = self._run(99)
        b = self._run(99)
        self.assertEqual([t.hp for t in a], [t.hp for t in b])
        self.assertEqual([t.damage for t in a], [t.damage for t in b])


class TestNarrateClassMoves(unittest.TestCase):
    """Turn.narrate(names, class_moves=()): pool ofensivo ampliado.

    Sorteo cosmético (secrets), independiente del rng de simulación.
    """

    NAMES = ("Aldric", "Vex")
    MOVES = ("Bola de Fuego", "Tormenta de Rayos", "Lanza de Hielo")

    def _turn(self, **kwargs):
        kwargs.setdefault("attacker", 0)
        kwargs.setdefault("hp", (100, 88))
        kwargs.setdefault("damage", 12)
        kwargs.setdefault("text", "{a} lanza un rayo arcano contra {d}")
        return Turn(**kwargs)

    def test_seleccion_y_frontera_del_sorteo(self):
        # k < len(moves) elige class_moves[k]; k == len(moves) deja texto base.
        turn = self._turn()
        for k, esperado in [
            (0, "Aldric usa Bola de Fuego contra Vex (12 pv de daño)"),
            (len(self.MOVES) - 1,
             "Aldric usa Lanza de Hielo contra Vex (12 pv de daño)"),
            (len(self.MOVES),
             "Aldric lanza un rayo arcano contra Vex (12 pv de daño)"),
        ]:
            with self.subTest(k=k), patch("deathbattle.secrets.randbelow",
                                          return_value=k):
                self.assertEqual(turn.narrate(self.NAMES, self.MOVES), esperado)

    def test_sin_class_moves_o_sin_dano_no_hay_sorteo(self):
        with patch("deathbattle.secrets.randbelow",
                   side_effect=AssertionError("no debe sortearse")):
            self.assertEqual(
                self._turn().narrate(self.NAMES),
                "Aldric lanza un rayo arcano contra Vex (12 pv de daño)")
            self.assertEqual(
                self._turn(text="{a} lanza un rayo arcano, pero {d} lo esquiva ágilmente",
                           damage=0).narrate(self.NAMES, self.MOVES),
                "Aldric lanza un rayo arcano, pero Vex lo esquiva ágilmente (sin daño)")

    def test_contraataque_y_huida_preservados_con_class_move(self):
        turn = self._turn(
            text="¡Contraataque! {a} golpea a {d} con su espada rúnica",
            hp=(100, 9), defender_fled=True)
        with patch("deathbattle.secrets.randbelow", return_value=1):
            self.assertEqual(
                turn.narrate(self.NAMES, self.MOVES),
                "¡Contraataque! Aldric usa Tormenta de Rayos contra Vex"
                " (12 pv de daño). ¡Vex huye de la arena!")

    def test_simulacion_intercalando_narrate_no_se_altera(self):
        for seed in range(20):
            rng = random.Random(seed)
            with patch("deathbattle.secrets.randbelow", return_value=0):
                for t in simulate_battle(rng):
                    antes = (t.hp, t.damage)
                    frase = t.narrate(self.NAMES, self.MOVES)
                    self.assertEqual((t.hp, t.damage), antes)
                    self.assertIn(self.NAMES[t.attacker], frase)
                    self.assertIn(str(t.damage) if t.damage else "sin daño",
                                 frase)


class TestNarrateExclusive(unittest.TestCase):
    """Turn.narrate(..., exclusive=True): todo el turno sale de class_moves."""

    NAMES = ("Aldric", "Vex")
    MOVES = ("Bola de Fuego", "Tormenta de Rayos", "Lanza de Hielo")

    def _turn(self, **kwargs):
        kwargs.setdefault("attacker", 0)
        kwargs.setdefault("hp", (100, 88))
        kwargs.setdefault("damage", 12)
        kwargs.setdefault("text", "{a} lanza un rayo arcano contra {d}")
        return Turn(**kwargs)

    def test_golpe_exclusivo_sortea_solo_class_moves(self):
        turn = self._turn()
        for k, move in enumerate(self.MOVES):
            with self.subTest(k=k), patch("deathbattle.secrets.randbelow",
                                           return_value=k):
                self.assertEqual(
                    turn.narrate(self.NAMES, self.MOVES, exclusive=True),
                    "Aldric usa %s contra Vex (12 pv de daño)" % move)

    def test_esquiva_exclusiva_con_preparacion_y_contraataque(self):
        # Esquiva pura: sólo el texto de esquiva con class_move.
        turn = self._turn(
            damage=0,
            text="{a} lanza un rayo arcano, pero {d} lo esquiva ágilmente")
        with patch("deathbattle.secrets.randbelow", return_value=1):
            self.assertEqual(
                turn.narrate(self.NAMES, self.MOVES, exclusive=True),
                "Aldric usa Tormenta de Rayos contra Vex, pero Vex lo esquiva"
                " (sin daño)")
        # Esquiva con preparación de contraataque preservada.
        turn = self._turn(
            damage=0,
            text="{a} lanza un rayo arcano, pero {d} lo esquiva ágilmente"
                 ". {d} prepara un contraataque")
        with patch("deathbattle.secrets.randbelow", return_value=2):
            self.assertEqual(
                turn.narrate(self.NAMES, self.MOVES, exclusive=True),
                "Aldric usa Lanza de Hielo contra Vex, pero Vex lo esquiva"
                 ". Vex prepara un contraataque (sin daño)")
        # Contraataque preparado + golpe: prefijo y daño preservados.
        turn = self._turn(
            text="¡Contraataque! {a} golpea a {d} con su espada rúnica")
        with patch("deathbattle.secrets.randbelow", return_value=0):
            self.assertEqual(
                turn.narrate(self.NAMES, self.MOVES, exclusive=True),
                "¡Contraataque! Aldric usa Bola de Fuego contra Vex"
                " (12 pv de daño)")

    def test_huida_preservada_en_exclusivo(self):
        turn = self._turn(hp=(100, 9), defender_fled=True)
        with patch("deathbattle.secrets.randbelow", return_value=1):
            self.assertEqual(
                turn.narrate(self.NAMES, self.MOVES, exclusive=True),
                "Aldric usa Tormenta de Rayos contra Vex (12 pv de daño)"
                ". ¡Vex huye de la arena!")

    def test_exclusivo_sin_class_moves_cae_en_texto_original(self):
        with patch("deathbattle.secrets.randbelow",
                   side_effect=AssertionError("no debe sortearse")):
            self.assertEqual(
                self._turn().narrate(self.NAMES, exclusive=True),
                "Aldric lanza un rayo arcano contra Vex (12 pv de daño)")
            self.assertEqual(
                self._turn(damage=0,
                           text="{a} lanza un rayo arcano, pero {d} lo esquiva"
                                " ágilmente").narrate(self.NAMES, exclusive=True),
                "Aldric lanza un rayo arcano, pero Vex lo esquiva ágilmente"
                " (sin daño)")

    def test_no_exclusivo_inalterado_en_esquiva(self):
        # Sin exclusive, la esquiva nunca usa class_moves ni sortea.
        turn = self._turn(
            damage=0,
            text="{a} lanza un rayo arcano, pero {d} lo esquiva ágilmente")
        with patch("deathbattle.secrets.randbelow",
                   side_effect=AssertionError("no debe sortearse")):
            self.assertEqual(
                turn.narrate(self.NAMES, self.MOVES),
                "Aldric lanza un rayo arcano, pero Vex lo esquiva ágilmente"
                " (sin daño)")

    def test_exclusivo_en_simulacion_completa_solo_class_moves(self):
        # Todos los turnos de peleas reales, narrados en exclusivo, mencionan
        # un class_move y conservan daño/huida/contraataque.
        import re
        patron = re.compile(
            r"usa (?:%s) contra" % "|".join(map(re.escape, self.MOVES)))
        for seed in range(20):
            rng = random.Random(seed)
            with patch("deathbattle.secrets.randbelow", return_value=0):
                for t in simulate_battle(rng):
                    antes = (t.hp, t.damage)
                    frase = t.narrate(self.NAMES, self.MOVES, exclusive=True)
                    self.assertEqual((t.hp, t.damage), antes)
                    self.assertRegex(frase, patron)
                    self.assertIn(self.NAMES[t.attacker], frase)
                    self.assertIn(str(t.damage) if t.damage else "sin daño",
                                 frase)
                    if t.defender_fled:
                        self.assertIn("huye de la arena", frase)


class TestEventos(unittest.TestCase):
    def test_eventos_y_dano_neto(self):
        for hp, roll, finish, remaining, label in [
            (100, .01, .9, 100, 'Resbalón'),
            (100, .03, .9, 76, 'Golpe crítico'),
            (30, .08, .9, 22, 'Segundo aire'),
            (18, .08, .9, 1, 'Último aliento'),
            (18, .90, .005, 0, 'Remate legendario'),
            (18, .90, .03, 0, 'Humillación'),
        ]:
            with self.subTest(label=label), patch('deathbattle.MAX_HP', hp):
                rng = Mock()
                rng.randrange.side_effect = [0, 0, 18]
                rng.random.side_effect = [.9, roll, finish]
                turn = next(simulate_battle(rng))
                self.assertEqual(turn.hp[1], remaining)
                self.assertEqual(turn.damage, hp - remaining)
                self.assertIn(label, turn.narrate(('A', 'B'), ('Rayo',), exclusive=True))

    def test_salvacion_y_resbalon_limitados(self):
        for seed in range(1000):
            turns = list(simulate_battle(random.Random(seed)))
            for attacker in (0, 1):
                events = [t.event for t in turns if t.attacker == attacker]
                self.assertLessEqual(events.count('Resbalón'), 1)
                self.assertLessEqual(sum(e.startswith(('💚', '🛡️')) for e in events), 1)


class TestCalibracion(unittest.TestCase):
    """Ventaja de reacción: P(gana quien abre) ≈ 50%, sin sesgo por posición."""

    N = 20000

    @staticmethod
    def _ganador(turns):
        return turns[-1].attacker  # gana quien da el golpe final (KO o huida)

    def test_equidad_en_muestra_amplia(self):
        """Un solo recorrido de N peleas: P(gana quien abre) y P(gana el
        luchador 0) ambas en [49%, 51%]."""
        victorias_opener = 0
        victorias_0 = 0
        for seed in range(self.N):
            turns = list(simulate_battle(random.Random(seed)))
            if self._ganador(turns) == turns[0].attacker:
                victorias_opener += 1
            if self._ganador(turns) == 0:
                victorias_0 += 1
        p_opener = victorias_opener / self.N
        p_0 = victorias_0 / self.N
        self.assertLessEqual(p_opener, 0.51,
                             "ventaja del que abre demasiado alta: %.4f" % p_opener)
        self.assertGreaterEqual(p_opener, 0.49,
                                "ventaja del que abre demasiado baja: %.4f" % p_opener)
        self.assertLessEqual(p_0, 0.51,
                             "sesgo hacia el luchador 0 demasiado alto: %.4f" % p_0)
        self.assertGreaterEqual(p_0, 0.49,
                                "sesgo contra el luchador 0 demasiado alto: %.4f" % p_0)

    def test_bonus_reaccion_una_vez_y_solo_para_el_reactor(self):
        # El que no abrió suma +8 PV en su primera acción ofensiva. El bonus
        # se retiene hasta el primer acierto: si ese golpe es esquivado, no se
        # consume y se aplica al siguiente (ver [0, 0, 16, 20] en el test de
        # contraataque, donde B lo cobra en su segundo intento).
        rng = Mock()
        rng.random = Mock(return_value=0.9)  # nunca esquiva ni huye
        rng.randrange.side_effect = lambda start, stop=None: 0 if stop is None else start
        turns = [t for t in simulate_battle(rng)][:4]
        # A abre (randrange(2) -> 0); B reacciona con 12+8=20 en su primer golpe.
        self.assertEqual([t.attacker for t in turns], [0, 1, 0, 1])
        self.assertEqual([t.damage for t in turns], [12, 20, 12, 12])


if __name__ == "__main__":
    unittest.main()
