import unittest

from leaderboard import karma_page


class KarmaPageTests(unittest.TestCase):
    def test_segunda_pagina_continua_sin_repetir_el_podio(self):
        members = [{'name': f'Usuario{i}', 'karma': 12 - i} for i in range(1, 13)]
        first = karma_page(members, 1, 'y karma')
        last = karma_page(members, 2, 'y karma')
        self.assertEqual(len(first.description.splitlines()), 10)
        self.assertTrue(first.description.startswith('🥇 Usuario1:'))
        self.assertIn('🏅 Usuario10:', first.description)
        self.assertIn('Página 1 de 2 · Siguiente: y karma 2', first.footer.text)
        self.assertEqual(last.description.splitlines(), ['🏅 Usuario11:   1', '💩 Usuario12:   0'])
        self.assertEqual(last.footer.text, 'Página 2 de 2')

    def test_diez_usuarios_no_crean_una_segunda_pagina(self):
        members = [{'name': 'Rival', 'karma': 3}] * 10
        self.assertEqual(karma_page(members, 1, 'y ranking').footer.text, 'Página 1 de 1')
        with self.assertRaisesRegex(ValueError, 'Esa página no existe'):
            karma_page(members, 2, 'y ranking')
