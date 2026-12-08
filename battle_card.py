"""Renderiza una tarjeta Death Battle para compartir en Discord."""

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps


_WIDTH, _HEIGHT = 1200, 675
_FONT = Path(__file__).parent / "fonts" / "MPLUS2-Bold.ttf"


def _font(size):
    try:
        return ImageFont.truetype(str(_FONT), size)
    except OSError:
        return ImageFont.load_default()


def _fit_name(draw, name, max_width, size=34):
    name = str(name).strip() or "?"
    font = _font(size)
    measure = lambda text, selected_font: draw.textbbox(
        (0, 0), text, font=selected_font, stroke_width=1
    )[2]
    while size > 15 and measure(name, font) > max_width:
        size -= 1
        font = _font(size)
    if measure(name, font) > max_width:
        ellipsis = "…"
        shortened = name
        while shortened and measure(shortened + ellipsis, font) > max_width:
            shortened = shortened[:-1]
        name = shortened + ellipsis
    return name, font


def _portrait(canvas, raw, center, color, name):
    cx, cy = center
    size = 385
    image = None
    if raw:
        try:
            image = Image.open(BytesIO(raw)).convert("RGB")
            image = ImageOps.fit(image, (size, size), centering=(0.5, 0.35))
        except (OSError, ValueError, Image.DecompressionBombError):
            image = None
    if image is None:
        image = Image.new("RGB", (size, size), (24, 27, 34))
        d = ImageDraw.Draw(image)
        initials = "".join(part[0] for part in name.split() if part)[:2].upper() or "?"
        d.text((size / 2, size / 2), initials, font=_font(112), fill=color,
               anchor="mm", stroke_width=2, stroke_fill=(8, 10, 16))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).polygon([(0, 0), (size, 0), (size, size * .78), (size * .78, size), (0, size)], fill=255)
    canvas.paste(image, (int(cx - size / 2), int(cy - size / 2)), mask)


def render_battle_card(names, avatars):
    """Devuelve un PNG listo para adjuntar; avatars son PNGs o None."""
    if len(names) != 2 or len(avatars) != 2:
        raise ValueError("names y avatars deben contener exactamente dos elementos")
    image = Image.new("RGB", (_WIDTH, _HEIGHT), (10, 13, 20))
    draw = ImageDraw.Draw(image)
    # Textura angular y dos campos cromáticos de cartelera.
    draw.polygon([(0, 0), (600, 0), (430, 675), (0, 675)], fill=(35, 20, 27))
    draw.polygon([(600, 0), (1200, 0), (1200, 675), (430, 675)], fill=(15, 27, 39))
    for x in range(-500, 1300, 56):
        draw.line((x, 0, x + 240, 675), fill=(31, 34, 40), width=1)
    _portrait(image, avatars[0], (300, 305), (255, 84, 57), str(names[0]))
    _portrait(image, avatars[1], (900, 305), (63, 190, 255), str(names[1]))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, _WIDTH, 8), fill=(245, 193, 75))
    draw.text((_WIDTH / 2, 63), "DEATH BATTLE", font=_font(51), fill=(255, 246, 224),
              anchor="mm", stroke_width=2, stroke_fill=(0, 0, 0))
    draw.line((390, 111, 810, 111), fill=(245, 193, 75), width=3)
    for name, x, color in ((names[0], 300, (255, 112, 82)), (names[1], 900, (94, 199, 255))):
        label, font = _fit_name(draw, name, 500)
        draw.text((x, 565), label, font=font, fill=(255, 255, 255), anchor="mm",
                  stroke_width=2, stroke_fill=(0, 0, 0))
        draw.line((x - 125, 601, x + 125, 601), fill=color, width=5)
    draw.polygon([(600, 240), (685, 337), (600, 434), (515, 337)], fill=(245, 193, 75))
    draw.text((600, 337), "VS", font=_font(50), fill=(15, 16, 20), anchor="mm")
    draw.rectangle((0, _HEIGHT - 7, _WIDTH, _HEIGHT), fill=(245, 193, 75))
    output = BytesIO()
    image.save(output, format="PNG")
    output.seek(0)
    return output
