import asyncio
from collections import defaultdict
import secrets

import discord
from discord.ext import commands
from discord import app_commands


def assignments(players):
    order = players.copy()
    secrets.SystemRandom().shuffle(order)
    return {str(a): b for a, b in zip(order, order[1:] + order[:1])}


class SecretSanta(commands.Cog):
    def __init__(self, bot):
        self.events = bot.secret_santa
        self.locks = defaultdict(asyncio.Lock)

    @app_commands.command(name='amigosecreto', description='Inscríbete en el amigo secreto abierto del servidor.')
    @app_commands.guild_only()
    async def join(self, interaction: discord.Interaction):
        event = await asyncio.to_thread(
            self.events.find_one_and_update,
            {'open_for': str(interaction.guild.id), 'pairs': {'$exists': False}},
            {'$addToSet': {'players': interaction.user.id}})
        if not event:
            message = 'No hay un amigo secreto abierto en este servidor.'
        elif interaction.user.id in event['players']:
            message = f"Ya estás en la lista de **{event['edition']}**."
        else:
            message = f"🎁 Inscripción confirmada en **{event['edition']}**. Activa tus DM."
        await interaction.edit_original_response(content=message)

    @app_commands.command(name='sortear', description='Sortea el amigo secreto abierto o reintenta los DM (rol admin).')
    @app_commands.describe(test='True simula el reparto (por defecto). False envía los DM.', edicion='Nombre de una edición cerrada o con DM pendientes')
    @app_commands.guild_only()
    async def draw(self, interaction: discord.Interaction, test: bool = True,
                   edicion: str | None = None):
        if not any(role.name.casefold() == 'admin' for role in interaction.user.roles):
            return await interaction.edit_original_response(content='Solo el rol admin puede hacer el sorteo.')
        async with self.locks[interaction.guild.id]:
            await self.deliver(interaction, edicion, trial=test)

    async def deliver(self, interaction, edition, *, trial):
        guild = interaction.guild
        query = ({'_id': f'{guild.id}:{edition.strip().casefold()}'} if edition
                 else {'open_for': str(guild.id)})
        event = await asyncio.to_thread(self.events.find_one, query)
        if not event:
            return await interaction.edit_original_response(
                content='No encontré el sorteo. Para una edición cerrada indica su nombre en /sortear.')
        key = event['_id']
        edition = key.split(':', 1)[1]
        if len(event['players']) < 2:
            return await interaction.edit_original_response(content='Se necesitan al menos dos inscritos en esa edición.')

        players = event['players']
        if trial or 'pairs' not in event:
            if any(guild.get_member(uid) is None for uid in players):
                return await interaction.edit_original_response(content='No encuentro a todos los inscritos en el servidor. No se sorteó.')
            pairs = assignments(players)
            if trial:
                return await interaction.edit_original_response(
                    content=f'🧪 Prueba de **{edition}** · {len(pairs)} asignaciones simuladas. '
                            'No se guardaron cambios ni se enviaron DM. La prueba no verifica la recepción de mensajes.')
            # Close only if no one joined since we read the list.
            result = await asyncio.to_thread(
                self.events.update_one,
                {'_id': key, 'open_for': event.get('open_for'), 'players': players, 'pairs': {'$exists': False}},
                {'$set': {'pairs': pairs}, '$unset': {'open_for': ''}})
            if not result.modified_count:
                return await interaction.edit_original_response(content='Cambió la inscripción o el sorteo. Repite el comando.')
        else:
            pairs = event['pairs']

        pending = 0
        for uid in players:
            if uid in event.get('sent', []):
                continue
            member = guild.get_member(uid)
            if member is None:
                pending += 1
                continue
            try:
                await member.send(
                    f'🎁 Amigo secreto de **{discord.utils.escape_markdown(guild.name)}** '
                    f'({edition})\nTe toca regalarle a <@{pairs[str(uid)]}>.',
                    allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pending += 1
                continue
            await asyncio.to_thread(self.events.update_one, {'_id': key},
                                    {'$addToSet': {'sent': uid}})

        if pending:
            await interaction.edit_original_response(content=f'Quedan {pending} DM pendientes. Revisen sus mensajes privados. '
                           f'Para reintentar: `/sortear test:false edicion:{edition}`.')
        else:
            await interaction.edit_original_response(content=f'🎁 Sorteo completado. Los {len(players)} DM ya se enviaron.')


async def setup(bot):
    await bot.add_cog(SecretSanta(bot))
