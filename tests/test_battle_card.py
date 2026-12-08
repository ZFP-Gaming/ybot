import unittest
from io import BytesIO

from PIL import Image

from PIL import ImageDraw

from battle_card import _fit_name, render_battle_card


class TestBattleCard(unittest.TestCase):
    def test_png_rebobinado_con_retratos_y_nombre_extenso(self):
        avatar = BytesIO()
        Image.new("RGB", (40, 60), "red").save(avatar, "PNG")
        result = render_battle_card(
            ("Un nombre extraordinariamente largo para el cartel", "Rival"),
            (avatar.getvalue(), None),
        )
        self.assertEqual(result.tell(), 0)
        image = Image.open(result)
        self.assertEqual(image.format, "PNG")
        self.assertEqual(image.size, (1200, 675))

    def test_imagen_ilegible_usa_iniciales(self):
        result = render_battle_card(("?", "Otra persona"), (b"no es una imagen", None))
        self.assertEqual(Image.open(result).size, (1200, 675))

    def test_rechaza_cantidad_incorrecta(self):
        with self.assertRaises(ValueError):
            render_battle_card(("Solo uno",), (None, None))

    def test_nombre_extremo_se_ajusta_con_ellipsis_al_ancho(self):
        draw = ImageDraw.Draw(Image.new("RGB", (1, 1)))
        label, font = _fit_name(draw, "W" * 64, 500)
        self.assertTrue(label.endswith("…"))
        self.assertLessEqual(draw.textbbox((0, 0), label, font=font, stroke_width=1)[2], 500)


if __name__ == "__main__":
    unittest.main()
