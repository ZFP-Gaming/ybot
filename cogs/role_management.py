import asyncio
import logging

import discord
from discord.ext import commands
from pymongo.errors import PyMongoError

from voice_connection import ficha_setting_key

logger = logging.getLogger(__name__)

class RoleManagement(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @discord.app_commands.command(name='ficha', description='Configura la autoconexión del bot en este servidor.')
    @discord.app_commands.describe(accion='on para activar u off para desactivar')
    async def slash_ficha(self, interaction, accion: str):
        ctx = await commands.Context.from_interaction(interaction)
        await self.summon_bot(ctx, accion=accion)

    @commands.command(aliases=['ficha'])
    async def summon_bot(self, ctx, *, accion=''):
        """Activa o desactiva la autoconexión persistente del bot en este servidor."""
        if ctx.guild is None:
            await ctx.send('Ficha solo se puede usar dentro de un servidor.')
            return
        accion = accion.strip().lower()
        if accion not in ('on', 'off'):
            await ctx.send(f'Usa `{ctx.prefix}ficha on` o `{ctx.prefix}ficha off`.')
            return
        if not ctx.author.guild_permissions.manage_guild:
            await ctx.send('Necesitas el permiso `Administrar servidor` para usar este comando.')
            return

        enabled = accion == 'on'
        try:
            await asyncio.to_thread(
                self.bot.ficha_settings.update_one,
                {'_id': ficha_setting_key(ctx.guild.id)},
                {'$set': {'enabled': enabled}},
                upsert=True,
            )
        except PyMongoError:
            logger.exception('No pude guardar el ajuste de autoconexión para el guild %s', ctx.guild.id)
            await ctx.send('No pude guardar el ajuste de autoconexión. Intenta de nuevo más tarde.')
            return

        await ctx.send(
            f'Autoconexión {"activada" if enabled else "desactivada"} para este servidor.'
        )

    @commands.command(aliases=['contratar'])
    async def hire(self, ctx):
        if ctx.message.author.id == 121417708469223428:
            role = discord.utils.get(ctx.message.guild.roles, name = "recorrido")
            channel = discord.utils.get(ctx.guild.channels, name="recorrido")
            member = ctx.message.mentions[0]
            await member.add_roles(role)
            await channel.send(f'🚌 {member.mention} 🤗')

    @commands.command(aliases=['despedir'])
    async def fire(self, ctx):
        if ctx.message.author.id == 121417708469223428:
            role = discord.utils.get(ctx.message.guild.roles, name = "recorrido")
            channel = discord.utils.get(ctx.guild.channels, name="recorrido")
            member = ctx.message.mentions[0]
            await member.remove_roles(role)
            await channel.send(f'🥾💥 {member.mention}')

    @commands.command(aliases=['magia'])
    async def tcg_add(self, ctx):
        if ctx.message.author.id == 364613350623281164:
            role = discord.utils.get(ctx.message.guild.roles, name = "tcg-flip")
            member = ctx.message.mentions[0]
            await member.add_roles(role)

    @commands.command(aliases=['antimagia'])
    async def tcg_remove(self, ctx):
        if ctx.message.author.id == 364613350623281164:
            role = discord.utils.get(ctx.message.guild.roles, name = "tcg-flip")
            member = ctx.message.mentions[0]
            await member.remove_roles(role)

    @commands.command(aliases=['sixtosas'])
    async def pocado_add(self, ctx):
        if ctx.message.author.id == 655116194562703390:
            role = discord.utils.get(ctx.message.guild.roles, name = "pocaditos")
            member = ctx.message.mentions[0]
            await member.add_roles(role)

    @commands.command(aliases=['rer'])
    async def pocado_delete(self, ctx):
        if ctx.message.author.id == 655116194562703390:
            role = discord.utils.get(ctx.message.guild.roles, name = "pocaditos")
            member = ctx.message.mentions[0]
            await member.remove_roles(role)

async def setup(bot: commands.Bot):
    await bot.add_cog(RoleManagement(bot))
