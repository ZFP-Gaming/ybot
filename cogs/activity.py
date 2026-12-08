import logging
import random
from pathlib import Path

import discord
import yaml
from discord.ext import commands


logger = logging.getLogger('discord')
STATUS_FILE = Path(__file__).resolve().parents[1] / 'translations' / 'base.es.yml'


class Activity(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        with STATUS_FILE.open(encoding='utf-8') as source:
            statuses = yaml.safe_load(source)['es']['statuses']
        self.statuses = {verb: phrases for verb, phrases in statuses.items() if phrases}

    async def set_activity(self, verb, text):
        # Send the whole phrase: the compact member list can omit native activity labels.
        await self.bot.change_presence(activity=discord.CustomActivity(f'{verb.capitalize()} {text}'))

    @commands.Cog.listener()
    async def on_ready(self):
        logger.info('Ybot conectado a Discord')
        if self.statuses:
            verb = random.choice(tuple(self.statuses))
            await self.set_activity(verb, random.choice(self.statuses[verb]))

    @commands.command()
    async def activity(self, ctx, *, message=''):
        logger.info('%s >> %s', ctx.author.name, ctx.message.content)
        verb, _, text = message.partition(',')
        verb, text = verb.strip().lower(), text.strip()
        if verb not in ('viendo', 'escuchando', 'jugando') or not text:
            await ctx.send(f'Usa `{ctx.prefix}activity viendo,algo` (viendo, escuchando o jugando).')
            return
        await self.set_activity(verb, text)


async def setup(bot):
    await bot.add_cog(Activity(bot))
