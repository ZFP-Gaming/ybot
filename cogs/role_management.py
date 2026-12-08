import discord
from discord.ext import commands

class RoleManagement(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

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

    @commands.command(aliases=['ficha'])
    async def summon_bot(self, ctx, *, accion=''):
        """Alterna tu rol ficha, o usa activar, desactivar o estado."""
        if ctx.guild is None:
            await ctx.send('Ficha solo se puede usar dentro de un servidor.')
            return
        accion = accion.strip().lower()
        if accion not in ('', 'activar', 'desactivar', 'estado'):
            await ctx.send('Usa `ficha` sin argumentos para alternar, o añade `activar`, `desactivar` o `estado`.')
            return
        role = discord.utils.get(ctx.guild.roles, name='ficha')
        if role is None:
            await ctx.send('No existe el rol `ficha` en este servidor.')
            return

        member = ctx.author
        activo = role in member.roles
        activar = not activo if not accion else accion == 'activar'
        if accion == 'estado' or activar == activo:
            await ctx.send(f'Ficha está {"activada" if activo else "desactivada"} para ti.')
            return

        try:
            if activar:
                await member.add_roles(role)
            else:
                await member.remove_roles(role)
        except discord.Forbidden:
            await ctx.send('No puedo cambiar tu rol `ficha`. Revisa mis permisos y la posición del rol del bot.')
            return

        await ctx.send(f'Ficha {"activada" if activar else "desactivada"} para ti.')
        if activar:
            general = discord.utils.get(ctx.guild.text_channels, name='general')
            if general is not None:
                try:
                    await general.send(f'{member.mention} se cree ficha')
                except discord.Forbidden:
                    pass  # El anuncio es opcional; el rol ya está asignado.

async def setup(bot: commands.Bot):
    await bot.add_cog(RoleManagement(bot))
