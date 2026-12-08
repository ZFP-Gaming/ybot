import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import discord
from discord.ext import commands


class ActivityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = commands.Bot(command_prefix='y ', intents=discord.Intents.none())
        self.bot.change_presence = AsyncMock()
        await self.bot.load_extension('cogs.activity')

    def assert_status(self, expected):
        activity = self.bot.change_presence.await_args.kwargs['activity']
        self.assertEqual(activity.to_dict(), {'type': 4, 'name': 'Custom Status', 'state': expected})

    async def test_ready_uses_configured_phrases_without_numbered_keys(self):
        from cogs.activity import Activity

        with TemporaryDirectory() as directory:
            path = Path(directory) / 'base.es.yml'
            path.write_text('es:\n  statuses:\n    jugando:\n      - cartas\n      - dominó\n    viendo: []\n',
                            encoding='utf-8')
            with patch('cogs.activity.STATUS_FILE', path):
                cog = Activity(self.bot)
        with patch('cogs.activity.random.choice', side_effect=lambda values: values[-1]):
            await cog.on_ready()
        self.assert_status('Jugando dominó')

    async def test_manual_activity_keeps_verb_and_full_text(self):
        ctx = SimpleNamespace(author=SimpleNamespace(name='Tester'), message=SimpleNamespace(content=''))
        command = self.bot.get_command('activity')
        for verb in ('viendo', 'escuchando', 'jugando'):
            with self.subTest(verb=verb):
                await command(ctx, message=f'{verb}, uno, dos')
                self.assert_status(f'{verb.capitalize()} uno, dos')
