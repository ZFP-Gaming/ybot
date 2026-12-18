import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import discord

from cogs.secret_santa import SecretSanta, assignments


class SecretSantaTests(unittest.IsolatedAsyncioTestCase):
    def test_pairs(self):
        for n in range(2, 100):
            players = list(range(n))
            pairs = assignments(players)
            self.assertCountEqual(players, pairs.values())
            self.assertTrue(all(pairs[str(i)] != i for i in players))

    async def test_retry(self):
        events = Mock()
        cog = SecretSanta(SimpleNamespace(secret_santa=events))
        members = {i: SimpleNamespace(send=AsyncMock()) for i in range(3)}
        ctx = SimpleNamespace(user=SimpleNamespace(roles=[]), edit_original_response=AsyncMock(),
                              guild=SimpleNamespace(id=42, name='Club', get_member=members.get),
                              prefix='ybot ')
        await cog.draw.callback(cog, ctx, test=False)
        events.find_one.assert_not_called()
        ctx.user.roles = [SimpleNamespace(name='Admin')]
        self.assertEqual([p.name for p in cog.draw.parameters], ['test'])
        events.find_one.return_value = None
        await cog.draw.callback(cog, ctx, test=False)
        self.assertIn('No hay', ctx.edit_original_response.await_args.kwargs['content'])
        events.find_one.assert_called_with({'open_for': '42', 'pairs': {'$exists': False}},
                                           sort=[('opened_at', -1), ('_id', -1)])
        events.find_one.return_value = {'_id': '42:club', 'edition': 'club', 'open_for': '42', 'players': [0, 1, 2]}
        for options in ({}, {'test': True}):
            await cog.draw.callback(cog, ctx, **options)
            self.assertIn('simuladas', ctx.edit_original_response.await_args.kwargs['content'])
        events.update_one.assert_not_called()
        for member in members.values():
            member.send.assert_not_awaited()
        members[1].send.side_effect = discord.Forbidden(Mock(status=403), 'blocked')
        await cog.draw.callback(cog, ctx, test=False)
        pairs = events.update_one.call_args_list[0].args[1]['$set']['pairs']
        events.find_one.return_value.update(pairs=pairs, sent=[0, 2])
        members[1].send.side_effect = None
        await cog.retry.callback(cog, ctx, edicion='club')
        self.assertEqual([m.send.await_count for m in members.values()], [1, 2, 1])
        self.assertEqual(*[call.args for call in members[1].send.await_args_list])
        self.assertNotIn('<@', str(ctx.edit_original_response.await_args_list))

    async def test_join(self):
        events = Mock()
        cog = SecretSanta(SimpleNamespace(secret_santa=events))
        ctx = SimpleNamespace(user=SimpleNamespace(id=55), guild=SimpleNamespace(id=42),
                              edit_original_response=AsyncMock())
        self.assertEqual(cog.join.name, 'amigosecreto')
        self.assertEqual(cog.join.parameters, [])
        parameter = cog.draw.parameters[0]
        self.assertEqual(parameter.name, 'test')
        self.assertEqual(parameter.type, discord.AppCommandOptionType.boolean)
        self.assertFalse(parameter.required)
        self.assertIs(parameter.default, True)
        for event, expected in [(None, 'No hay'), ({'edition': 'club', 'players': []}, 'confirmada'),
                                ({'edition': 'club', 'players': [55]}, 'Ya estás')]:
            events.find_one_and_update.return_value = event
            await cog.join.callback(cog, ctx)
            self.assertIn(expected, ctx.edit_original_response.await_args.kwargs['content'])
        events.find_one_and_update.assert_called_with(
            {'open_for': '42', 'pairs': {'$exists': False}}, {'$addToSet': {'players': 55}},
            sort=[('opened_at', -1), ('_id', -1)])
