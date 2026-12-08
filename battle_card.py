"""Renderiza una tarjeta Death Battle para compartir en Discord."""

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps


_FRAME = Path(__file__).parent / "images" / "deathbattle-frame.png"
# Ventanas transparentes del marco y centro de sus placas de nombre.
_PANELS = (
    ((78, 119, 540, 534), (314, 604), (255, 110, 76)),
    ((660, 119, 1122, 534), (886, 604), (92, 182, 255)),
)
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


def _portrait(raw, size, color, name):
    image = Image.new("RGB", size, (24, 27, 34))
    if raw:
        try:
            with Image.open(BytesIO(raw)) as source:
                avatar = ImageOps.fit(source.convert("RGBA"), size, centering=(0.5, 0.35))
            image.paste(avatar, mask=avatar.getchannel("A"))
            return image
        except (OSError, ValueError, Image.DecompressionBombError):
            pass
    initials = "".join(part[0] for part in str(name).split())[:2].upper() or "?"
    ImageDraw.Draw(image).text((size[0] // 2, size[1] // 2), initials, font=_font(112),
                               fill=color, anchor="mm")
    return image


def render_battle_card(names, avatars, *, loser=None):
    """Devuelve un PNG. Al terminar el duelo, loser indica el retrato que pasa a gris."""
    if len(names) != 2 or len(avatars) != 2:
        raise ValueError("names y avatars deben contener exactamente dos elementos")
    with Image.open(_FRAME) as frame:
        image = Image.new("RGB", frame.size, (24, 27, 34))
        for side, (box, _, color) in enumerate(_PANELS):
            left, top, right, bottom = box
            portrait = _portrait(avatars[side], (right - left, bottom - top), color, names[side])
            if side == loser:
                portrait = ImageOps.grayscale(portrait)
            image.paste(portrait, box)
        image.paste(frame, mask=frame.getchannel("A"))

    draw = ImageDraw.Draw(image)
    for name, (_, center, _) in zip(names, _PANELS):
        label, font = _fit_name(draw, name, 405, size=49)
        draw.text(center, label, font=font, fill=(255, 244, 218), anchor="mm")
    output = BytesIO()
    image.save(output, format="PNG")
    output.seek(0)
    return output
