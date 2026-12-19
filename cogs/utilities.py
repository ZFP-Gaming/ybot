import discord
import random
from PIL import Image, ImageDraw, ImageFont
from io import BytesIO
from discord.ext import commands

class Utilities(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @discord.app_commands.command(description='Envía un mensaje como el bot al canal elegido.')
    @discord.app_commands.guild_only()
    async def habla(self, interaction: discord.Interaction,
                    canal: discord.TextChannel | discord.Thread | discord.VoiceChannel | discord.StageChannel,
                    mensaje: discord.app_commands.Range[str, 1, 2000]):
        if not discord.utils.get(interaction.user.roles, name='admin'):
            result = 'Necesitas el rol admin para enviar mensajes con este comando.'
        elif not mensaje.strip():
            result = 'Escribe un mensaje con contenido.'
        else:
            mentions = discord.AllowedMentions(users=True, roles=False, everyone=False)
            try:
                sent = await canal.send(mensaje, allowed_mentions=mentions)
            except discord.Forbidden:
                result = 'No tengo permiso para escribir en ese canal.'
            except discord.HTTPException:
                result = 'Discord no confirmó el envío. Revisa el canal antes de reintentar.'
            else:
                result = f'Mensaje enviado a {canal.mention}. {sent.jump_url}'
        await interaction.edit_original_response(content=result)

    @commands.hybrid_command(description='Muestra la latencia del bot.')
    async def ping(self, ctx):
        await ctx.send(f'pong {int(self.bot.latency * 1000)}ms')

    @commands.hybrid_command(name='random', description='Elige una opción al azar entre varias separadas por comas.')
    async def random_choice(self, ctx, options):
        selected = random.choice(options.split(','))
        await ctx.send(f':game_die: {selected}')

    @commands.hybrid_command(description='Muestra el nombre del servidor.')
    async def info(self, ctx):
        await ctx.send(ctx.guild)

    @commands.command()
    async def zoom(self, ctx):
        avatar = ctx.message.mentions[0].avatar_url_as(format='png', size=256)
        data = BytesIO(await avatar.read())
        img = Image.open(data)
        img.save("profile.png", 'PNG')
        await ctx.send(file = discord.File("profile.png"))

async def setup(bot: commands.Bot):
    await bot.add_cog(Utilities(bot))
