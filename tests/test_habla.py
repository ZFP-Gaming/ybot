import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord

from cogs.utilities import Utilities


class HablaTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.channel = SimpleNamespace(mention='<#123>', send=AsyncMock())
        self.channel.send.return_value.jump_url = 'https://discord.com/channels/1/123/4'
        self.interaction = SimpleNamespace(user=SimpleNamespace(roles=[SimpleNamespace(name='admin')]),
                                           edit_original_response=AsyncMock())

    async def invoke(self, text):
        await Utilities.habla.callback(None, self.interaction, self.channel, text)
        return self.interaction.edit_original_response.await_args.kwargs['content']

    async def test_publica_texto_en_canal_elegido(self):
        text = '**Hola** @everyone'
        result = await self.invoke(text)
        self.channel.send.assert_awaited_once()
        self.assertEqual(self.channel.send.await_args.args, (text,))
        mentions = self.channel.send.await_args.kwargs['allowed_mentions']
        self.assertFalse(mentions.everyone)
        self.assertFalse(mentions.roles)
        self.assertIn(self.channel.send.return_value.jump_url, result)

    async def test_rechaza_vacio_y_sin_rol(self):
        await self.invoke('  ')
        self.interaction.user.roles = []
        self.assertIn('admin', await self.invoke('Hola'))
        self.channel.send.assert_not_awaited()

    async def test_sin_permiso_en_destino(self):
        self.channel.send.side_effect = discord.Forbidden(Mock(status=403), 'Forbidden')
        self.assertIn('permiso', await self.invoke('Hola'))
