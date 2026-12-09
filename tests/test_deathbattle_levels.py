# -*- coding: utf-8 -*-
"""Tests de la curva y títulos de niveles de Death Battle.

Cubre docs/death-battle-niveles.md: umbrales 1-100 (saltos acumulando
costes de forma independiente), títulos, arrastre del excedente,
máximo parcial y saturación en nivel 100.
"""

import unittest

from deathbattle_levels import DAILY_WINS, MAX_XP, WIN_XP, progress


class TestConstantes(unittest.TestCase):
    def test_valores_de_la_doc(self):
        self.assertEqual(WIN_XP, 100)
        self.assertEqual(DAILY_WINS, 3)
        self.assertEqual(MAX_XP, 197955)


class TestSaltos(unittest.TestCase):
    def test_los_99_saltos_con_costes_acumulados_independientes(self):
        """Justo antes y justo después de cada umbral, vía progress()."""
        inicio = progress(0)
        self.assertEqual((inicio.level, inicio.next_cost), (1, 100))
        acumulado = 0
        coste = 100
        for level in range(1, 100):
            siguiente_coste = coste + (5 if level < 9 else 45)
            with self.subTest(level=level):
                antes = progress(acumulado + coste - 1)
                self.assertEqual(antes.level, level)
                self.assertEqual(antes.next_cost, 1)

                despues = progress(acumulado + coste)
                self.assertEqual(despues.level, level + 1)
                self.assertEqual(despues.in_level, 0)
                self.assertEqual(
                    despues.next_cost,
                    None if level == 99 else siguiente_coste)
            acumulado += coste
            coste = siguiente_coste
        self.assertEqual(acumulado, MAX_XP)

    def test_ejemplos_de_la_tabla(self):
        # (nivel, título, XP acumulada mínima, victorias válidas desde cero)
        tabla = [(1, "Aspirante", 0, 0), (2, "Aspirante", 100, 1),
                 (10, "Duelista", 1080, 11),
                 (25, "Veterano de la arena", 8580, 86),
                 (50, "Maestro de la arena", 43580, 436),
                 (75, "Leyenda", 106705, 1068),
                 (100, "Inmortal", 197955, 1980)]
        for level, title, xp, wins in tabla:
            with self.subTest(level=level):
                p = progress(xp)
                self.assertEqual(p.level, level)
                self.assertEqual(p.title, title)
                self.assertEqual(p.xp, xp)
                self.assertEqual(p.in_level, 0)
                # La victoria número `wins` es la que alcanza el nivel.
                self.assertGreaterEqual(progress(wins * WIN_XP).level, level)
                if wins:
                    self.assertLess(
                        progress((wins - 1) * WIN_XP).level, level)


class TestArrastre(unittest.TestCase):
    def test_excedente_arrastra(self):
        # 200 XP: nivel 2 con 5 XP para el 3 (coste 105).
        p = progress(200)
        self.assertEqual((p.level, p.in_level, p.next_cost), (2, 100, 5))
        # 205 XP: nivel 3 exacto.
        p = progress(205)
        self.assertEqual((p.level, p.in_level, p.next_cost), (3, 0, 110))

    def test_uno_menos_que_umbral(self):
        p = progress(1079)
        self.assertEqual(p.level, 9)
        self.assertEqual(p.next_cost, 1)


class TestMaximoYSaturacion(unittest.TestCase):
    def test_maximo_parcial(self):
        p = progress(MAX_XP - 1)
        self.assertEqual((p.level, p.next_cost, p.xp), (99, 1, MAX_XP - 1))

    def test_saturacion_en_el_tope(self):
        for xp in (MAX_XP, MAX_XP + 1, MAX_XP * 2):
            with self.subTest(xp=xp):
                p = progress(xp)
                self.assertEqual((p.level, p.title, p.xp, p.in_level),
                                 (100, "Inmortal", MAX_XP, 0))
                self.assertIsNone(p.next_cost)

    def test_xp_negativa_rechazada(self):
        with self.assertRaises(ValueError):
            progress(-1)


if __name__ == "__main__":
    unittest.main()
