import unittest

from echo_mentions import resolve_user_mentions


class Member:
    def __init__(self, name, user_id):
        self.name = name
        self.mention = f"<@{user_id}>"


class TestResolveUserMentions(unittest.TestCase):
    def setUp(self):
        self.members = [Member("Ana", 111), Member("juan.perez", 222)]

    def test_resuelve_varias_menciones_con_puntuacion(self):
        self.assertEqual(
            resolve_user_mentions("@Ana y @juan.perez.", self.members),
            "<@111> y <@222>.",
        )

    def test_no_altera_ni_correos_ni_nombres_sin_arroba_ni_menciones_nativas(self):
        mensaje = "Ana, ana@juan.perez y <@111>"
        self.assertEqual(resolve_user_mentions(mensaje, self.members), mensaje)

    def test_conserva_desconocidos_y_no_parte_palabras_con_punto(self):
        self.assertEqual(
            resolve_user_mentions("@ana.bot @desconocido", self.members),
            "@ana.bot @desconocido",
        )

    def test_ambiguo_si_dos_miembros_comparten_nombre(self):
        miembros = [Member("Ana", 111), Member("ana", 333)]
        self.assertEqual(resolve_user_mentions("hola @Ana", miembros), "hola @Ana")

    def test_no_notifica_roles_globales(self):
        self.assertEqual(
            resolve_user_mentions("@everyone @here", self.members),
            "@everyone @here",
        )


if __name__ == "__main__":
    unittest.main()
