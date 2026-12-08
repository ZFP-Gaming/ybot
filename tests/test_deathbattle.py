# -*- coding: utf-8 -*-
"""Tests de invariantes del motor DeathBattle (daño exacto, KO real)."""

import random
import unittest

from deathbattle import MAX_HP, simulate_battle


class TestInvariantes(unittest.TestCase):
    def _run(self, seed):
        return list(simulate_battle(random.Random(seed)))

    def test_max_hp_constante(self):
        self.assertEqual(MAX_HP, 100)

    def test_ko_real_y_terminacion(self):
        for seed in range(50):
            turns = self._run(seed)
            self.assertTrue(turns)
            hp = turns[-1].hp
            self.assertTrue(hp[0] <= 0 or hp[1] <= 0,
                            "debe terminar con un KO real (seed %d)" % seed)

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
            # Turno final: KO exacto, sin overkill.
            self.assertEqual(min(turns[-1].hp), 0)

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
                               if t.attacker == 1 - luchador and t.damage == 0)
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


if __name__ == "__main__":
    unittest.main()
