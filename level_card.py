"""Presentación del progreso de nivel en un embed nativo de Discord."""

import discord


_BAR_WIDTH = 12
_BAR_FULL = "█"
_BAR_EMPTY = "░"


def _number(value):
    """Formato de miles legible y estable para la interfaz en español."""
    return f"{value:,}".replace(",", ".")


def _safe_name(member):
    name = discord.utils.escape_markdown(member.display_name, ignore_links=False)
    return discord.utils.escape_mentions(name)


def level_embed(member, estado, *, class_label, is_champion=False) -> discord.Embed:
    """Construye la tarjeta de nivel para un miembro y su LevelProgress."""
    embed = discord.Embed(
        title=f"Nivel {estado.level} · {estado.title}",
        description=f"Progreso de **{_safe_name(member)}**",
        color=discord.Colour.blue(),
    )
    embed.set_thumbnail(url=member.display_avatar.url)
    if is_champion:
        embed.description += "\n👑 Campeón chileno"
    embed.add_field(name="XP total", value=f"{_number(estado.xp)} XP", inline=True)
    embed.add_field(name="Clase", value=class_label, inline=True)

    if estado.next_cost is None:
        embed.add_field(
            name="Nivel máximo",
            value="Progreso completado · no hay otro nivel.",
            inline=False,
        )
        return embed

    tramo = estado.in_level + estado.next_cost
    filled = min(_BAR_WIDTH, estado.in_level * _BAR_WIDTH // tramo)
    bar = _BAR_FULL * filled + _BAR_EMPTY * (_BAR_WIDTH - filled)
    embed.add_field(
        name=f"Tramo al nivel {estado.level + 1}",
        value=f"`{bar}`\n"
              f"{_number(estado.in_level)} / {_number(tramo)} XP · "
              f"faltan **{_number(estado.next_cost)} XP**",
        inline=False,
    )
    return embed
