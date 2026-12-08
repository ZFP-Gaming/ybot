import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.ext import commands


class DeathBattleCommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = commands.Bot(command_prefix='y ', intents=discord.Intents.none())
        await self.bot.__aenter__()
        self.addAsyncCleanup(self.bot.close)
        await self.bot.load_extension('cogs.deathbattle')
        self.bot._connection.user = SimpleNamespace(id=1)

    async def context(self, text, mentions=()):
        message = SimpleNamespace(content=text, mentions=mentions, guild=None, attachments=[],
                                  author=SimpleNamespace(id=42), channel=SimpleNamespace(id=7),
                                  _state=self.bot._connection)
        ctx = await self.bot.get_context(message)
        ctx.send = AsyncMock()
        return ctx

    async def test_duelo_narrado_con_mencion_y_nombre_entre_comillas(self):
        avatar = Mock()
        avatar.replace.return_value.read = AsyncMock(return_value=b'')
        member = SimpleNamespace(id=123, display_name='Friday', display_avatar=avatar)
        ctx = await self.context('y deathbattle "Mago Lunar" <@!123>', [member])
        self.assertIs(ctx.command, self.bot.get_command('battle'))
        self.assertIs(self.bot.get_command('pelea'), ctx.command)
        edits = AsyncMock()
        ctx.send.return_value.edit = edits
        with patch('cogs.deathbattle.asyncio.sleep', new_callable=AsyncMock):
            await ctx.command.invoke(ctx)

        start = ctx.send.call_args.kwargs
        self.assertEqual(start['file'].filename, 'deathbattle.png')
        self.assertEqual([f.name for f in start['embed'].fields], ['Mago Lunar', 'Friday'])
        self.assertEqual([f.value for f in start['embed'].fields], ['100/100 PV'] * 2)
        avatar.replace.return_value.read.assert_awaited_once()
        ctx.send.assert_awaited_once()
        turns = [call.kwargs['embed'] for call in edits.await_args_list]
        for number, embed in enumerate(turns[:-1], 1):
            self.assertIn(f'Turno {number}', embed.title)
            self.assertTrue(embed.description)
            self.assertNotIn('0/100 PV', [f.value for f in embed.fields])
        winner, = [f.name for f in turns[-1].fields if f.value != '0/100 PV']
        self.assertIn(winner, turns[-1].title)
        self.assertIn(f'Turno {len(turns)}', turns[-1].description)

    async def test_entradas_invalidas_no_inician_combate(self):
        for args in ('', 'Solo', 'Un Nombre Dragón', 'Luna luna', '<@123> Dragón'):
            with self.subTest(args=args):
                ctx = await self.context(f'y battle {args}')
                await ctx.command.invoke(ctx)
                ctx.send.assert_awaited_once()
                self.assertTrue(ctx.send.call_args.args[0])
                self.assertNotIn('file', ctx.send.call_args.kwargs)

    async def test_canal_ocupado_se_libera_aun_si_se_borra_el_mensaje(self):
        ctx = await self.context('y battle A B')
        started = asyncio.Event()
        resume = asyncio.Event()

        async def edit(**kwargs):
            started.set()
            await resume.wait()
            raise RuntimeError('mensaje eliminado')

        ctx.send.return_value.edit = edit
        with patch('cogs.deathbattle.asyncio.sleep', new_callable=AsyncMock):
            active = asyncio.create_task(ctx.command.invoke(ctx))
            try:
                await asyncio.wait_for(started.wait(), timeout=3)
                other = await self.context('y battle C D')
                with self.assertRaises(commands.MaxConcurrencyReached):
                    await other.command.invoke(other)
            finally:
                resume.set()
                with self.assertRaises(commands.CommandInvokeError):
                    await active
            await other.command.invoke(other)
            other.send.return_value.edit.assert_awaited()
