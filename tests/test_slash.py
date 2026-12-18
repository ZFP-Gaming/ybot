import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.ext import commands

from cogs.deathbattle import DeathBattle


class SlashTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = commands.Bot(command_prefix='y ', intents=discord.Intents.none())
        self.addAsyncCleanup(self.bot.close)
        self.cog = DeathBattle(None, None, None)
        await self.bot.add_cog(self.cog)

    async def test_pelea_comparte_comando_y_resuelve_menciones(self):
        pelea = self.bot.tree.get_command('pelea')
        self.assertIs(pelea.wrapped, self.bot.get_command('battle'))
        self.assertIs(pelea.wrapped, self.bot.get_command('deathbattle'))
        rival = SimpleNamespace(id=12, display_name='Martina')
        ctx = SimpleNamespace(interaction=object(), message=SimpleNamespace(mentions=[]),
                              guild=Mock(), author=SimpleNamespace(id=42, display_name='Leo'))
        ctx.guild.get_member.return_value = rival
        with patch.object(self.cog, '_fight', new_callable=AsyncMock) as fight:
            await pelea.callback(self.cog, ctx, rivales='<@12> <la pala>')
            ctx.guild.get_member.assert_called_once_with(12)
            self.assertEqual(fight.await_args.args[1], [('Martina', rival), ('la pala', None)])

    async def test_winrate_rechaza_dos_objetivos(self):
        comando = self.bot.tree.get_command('winrate')
        self.assertEqual(comando.get_parameter('jugador').type, discord.AppCommandOptionType.user)
        ctx = SimpleNamespace(send=AsyncMock())
        with patch.object(commands.Context, 'from_interaction', return_value=ctx):
            await comando.callback(self.cog, Mock(), jugador=Mock(), personaje='la pala')
        ctx.send.assert_awaited_once_with('Elige un jugador o un personaje, solo uno.')
