import asyncio
import re

import discord
from discord.ext import commands

from battle_card import render_battle_card
from deathbattle import MAX_HP, simulate_battle


def resolve_fighter(argument, mentions):
    name = ' '.join(argument.split())
    mention = re.fullmatch(r'<@!?(\d+)>', name)
    if mention:
        member = next((m for m in mentions if m.id == int(mention[1])), None)
        if member is None:
            raise ValueError('No encontré a ese usuario. Selecciónalo desde las menciones de Discord.')
        return member.display_name, member
    if not 1 <= len(name) <= 64 or '<' in name or '>' in name:
        raise ValueError('Usa una mención de usuario o un nombre de entre 1 y 64 caracteres sin < ni >.')
    return name, None


async def read_avatar(member):
    if member is not None:
        try:
            return await member.display_avatar.replace(size=256, format='png').read()
        except discord.HTTPException:
            pass  # La cartelera usa iniciales cuando el avatar no está disponible.
    return None


def scoreboard(names, hp, title, narration):
    embed = discord.Embed(title=title, description=narration)
    for name, health in zip(names, hp):
        embed.add_field(name=name, value=f'{health}/{MAX_HP} PV')
    embed.set_image(url='attachment://deathbattle.png')
    return embed


def usage(ctx):
    return (f'Uso: `{ctx.prefix}battle @usuario1 @usuario2` o '
            f'`{ctx.prefix}battle "Mago Lunar" Dragón`. Pon entre comillas los nombres con espacios.')


class DeathBattle(commands.Cog):
    @commands.command(aliases=['deathbattle', 'pelea'], usage='<rival 1> <rival 2>')
    @commands.max_concurrency(1, per=commands.BucketType.channel, wait=False)
    async def battle(self, ctx, *rivales: str):
        """Narra un duelo por turnos entre dos usuarios o personajes."""
        if len(rivales) != 2:
            await ctx.send(usage(ctx))
            return
        try:
            fighters = [resolve_fighter(arg, ctx.message.mentions) for arg in rivales]
        except ValueError as error:
            await ctx.send(str(error))
            return

        names, members = zip(*fighters)
        if all(members) and members[0].id == members[1].id:
            await ctx.send('Elige dos rivales distintos.')
            return
        if names[0].casefold() == names[1].casefold():
            if not all(members):
                await ctx.send('Elige dos rivales con nombres distintos.')
                return
            names = tuple(m.name for m in members)

        avatars = await asyncio.gather(*(read_avatar(m) for m in members))
        card = await asyncio.to_thread(render_battle_card, names, avatars)
        names = tuple(discord.utils.escape_mentions(discord.utils.escape_markdown(n, ignore_links=False))
                      for n in names)
        embed = scoreboard(names, (MAX_HP, MAX_HP), '⚔️ Death Battle', '¡Los dos rivales entran a la arena!')
        with card:
            poster = discord.File(card, filename='deathbattle.png')
            message = await ctx.send(embed=embed, file=poster, allowed_mentions=discord.AllowedMentions.none())

        for number, turn in enumerate(simulate_battle(), 1):
            await asyncio.sleep(2)
            title = f'⚔️ Turno {number}'
            text = turn.narrate(names)
            if 0 in turn.hp:
                title = f'🏆 ¡Victoria de {names[turn.attacker]}!'
                text = f'Turno {number} · {text}'
            await message.edit(embed=scoreboard(names, turn.hp, title, text))

    @battle.error
    async def battle_error(self, ctx, error):
        if isinstance(error, commands.MaxConcurrencyReached):
            await ctx.send('Ya hay un combate en este canal. Espera a que termine para iniciar otro.')
        elif isinstance(error, commands.ArgumentParsingError):
            await ctx.send(usage(ctx))
        else:
            raise error


async def setup(bot):
    await bot.add_cog(DeathBattle())
