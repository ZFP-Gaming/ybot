import asyncio
import random
import re
import unittest
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.ext import commands
from PIL import Image
from deathbattle import Turn, simulate_battle


def _dig(document, path):
    """Recorre rutas punteadas ('winner.key') sobre documentos anidados."""
    value = document
    for part in path.split('.'):
        if not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    return value


class FakeHistoryCollection:
    """Doble en memoria de la colección Mongo del historial de Death Battle.

    Reproduce la forma de uso acordada:
    - update_one({'_id': ...}, {'$setOnInsert': document}, upsert=True)
    - count_documents({'scope': ..., 'winner.key'|'loser.key': ...})
    """

    def __init__(self):
        self.documents = {}
        self.updates = []
        self.queries = []

    def update_one(self, filter, update, upsert=False):
        self.updates.append((dict(filter), update, upsert))
        doc_id = filter['_id']
        inserted = doc_id not in self.documents
        if inserted and upsert:
            self.documents[doc_id] = dict(update['$setOnInsert'])
        return SimpleNamespace(matched_count=0 if inserted else 1,
                               upserted_id=doc_id if inserted else None)

    def count_documents(self, filter):
        self.queries.append(dict(filter))
        return sum(1 for document in self.documents.values()
                   if all(_dig(document, key) == expected
                          for key, expected in filter.items()))


class DeathBattleCommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = commands.Bot(command_prefix='y ', intents=discord.Intents.none())
        await self.bot.__aenter__()
        self.addAsyncCleanup(self.bot.close)
        self.history = FakeHistoryCollection()
        self.bot.deathbattle_history = self.history  # Se inyecta antes de cargar la extensión.
        await self.bot.load_extension('cogs.deathbattle')
        self.bot._connection.user = SimpleNamespace(id=1)
        # Las pruebas de KO usan un duelo reproducible.
        self.enterContext(patch('cogs.deathbattle.simulate_battle',
                                side_effect=lambda: simulate_battle(random.Random(0))))

    async def context(self, text, mentions=(), guild=None):
        message = SimpleNamespace(content=text, mentions=mentions, guild=guild, attachments=[],
                                  id=500, author=SimpleNamespace(id=42, display_name='Ernesto'),
                                  channel=SimpleNamespace(id=7), _state=self.bot._connection)
        ctx = await self.bot.get_context(message)
        ctx.send = AsyncMock()
        return ctx

    def sent_text(self, ctx):
        call = ctx.send.call_args
        return call.args[0] if call.args else call.kwargs.get('content', '')

    def record_fight(self, doc_id, scope, winner_key, loser_key,
                     winner_name='Ganador', loser_name='Perdedor'):
        self.history.documents[doc_id] = {
            'scope': scope,
            'winner': {'key': winner_key, 'name': winner_name},
            'loser': {'key': loser_key, 'name': loser_name},
            'finished_at': '2026-12-08T00:00:00',
        }

    def assert_winrate(self, text, wins, losses):
        expected = f'{100 * wins / (wins + losses):.1f}'
        self.assertRegex(text, rf'{re.escape(expected)}\s*%')
        self.assertRegex(text, rf'\b{wins}\b')
        self.assertRegex(text, rf'\b{losses}\b')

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

    async def test_reemplaza_la_card_de_las_dos_menciones_al_ko(self):
        members = []
        colors = [(200, 20, 50), (20, 100, 200)]
        for user_id, color in enumerate(colors, 10):
            data = BytesIO()
            Image.new('RGB', (32, 32), color).save(data, 'PNG')
            avatar = Mock()
            avatar.replace.return_value.read = AsyncMock(return_value=data.getvalue())
            members.append(SimpleNamespace(id=user_id, display_name=f'Rival_{user_id}', display_avatar=avatar))
        ctx = await self.context('y battle <@10> <@11>', mentions=members[::-1])
        uploads = []

        def capture(poster, embed):
            self.assertEqual(embed.image.url, f'attachment://{poster.filename}')
            with Image.open(poster.fp) as image:
                uploads.append([image.getpixel((250, 300)), image.getpixel((900, 300))])

        async def edit(*, embed, attachments=None):
            if '0/100 PV' in [field.value for field in embed.fields]:
                self.assertEqual(len(attachments or []), 1)
                capture(attachments[0], embed)
            else:
                self.assertIsNone(attachments)

        message = SimpleNamespace(edit=AsyncMock(side_effect=edit))

        async def send(*, file, embed, allowed_mentions):
            capture(file, embed)
            return message

        ctx.send.side_effect = send
        with patch('cogs.deathbattle.asyncio.sleep', new_callable=AsyncMock):
            await ctx.command.invoke(ctx)
        ctx.send.assert_awaited_once()
        for member in members:
            member.display_avatar.replace.return_value.read.assert_awaited_once()
        initial, final = uploads
        self.assertEqual(initial, colors)
        for i, field in enumerate(message.edit.await_args.kwargs['embed'].fields):
            if field.value == '0/100 PV':
                self.assertEqual(len(set(final[i])), 1)
            else:
                self.assertEqual(final[i], colors[i])

    async def test_entradas_invalidas_no_inician_combate(self):
        for args in ('', 'Solo', 'Un Nombre Dragón', 'Luna luna', '<@123> Dragón'):
            with self.subTest(args=args):
                ctx = await self.context(f'y battle {args}')
                await ctx.command.invoke(ctx)
                ctx.send.assert_awaited_once()
                self.assertTrue(ctx.send.call_args.args[0])
                self.assertNotIn('file', ctx.send.call_args.kwargs)
        self.assertEqual(self.history.updates, [])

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

    async def test_ko_persiste_ganador_anunciado_en_dm(self):
        avatar = Mock()
        avatar.replace.return_value.read = AsyncMock(return_value=b'')
        member = SimpleNamespace(id=123, display_name='Friday', display_avatar=avatar)
        ctx = await self.context('y deathbattle "Mago Lunar" <@!123>', [member])
        edits = AsyncMock()
        ctx.send.return_value.edit = edits
        with patch('cogs.deathbattle.asyncio.sleep', new_callable=AsyncMock):
            await ctx.command.invoke(ctx)

        self.assertEqual(len(self.history.updates), 1)
        filter, update, upsert = self.history.updates[0]
        self.assertEqual(filter, {'_id': 500})
        self.assertTrue(upsert)
        document = update['$setOnInsert']
        self.assertEqual(document['scope'], 'dm:7')
        self.assertIn('finished_at', document)

        final = edits.await_args_list[-1].kwargs['embed']
        winner_name, = [f.name for f in final.fields if f.value != '0/100 PV']
        loser_name, = [f.name for f in final.fields if f.value == '0/100 PV']
        self.assertIn(winner_name, final.title)
        keys = {'Mago Lunar': 'name:mago lunar', 'Friday': 'user:123'}
        self.assertEqual(document['winner'], {'key': keys[winner_name], 'name': winner_name})
        self.assertEqual(document['loser'], {'key': keys[loser_name], 'name': loser_name})
        self.assertEqual(self.history.documents[500], document)
        ctx.send.return_value.add_reaction.assert_not_awaited()

    async def test_huida_anuncia_y_registra_al_ganador_con_una_reaccion(self):
        ctx = await self.context('y pelea Luna Sol')
        turn = Turn(1, (10, 32), 12, '{a} golpea a {d}', defender_fled=True)
        with patch('cogs.deathbattle.simulate_battle', return_value=[turn]), \
             patch('cogs.deathbattle.random.choice', side_effect=lambda pool: pool[-1]) as choose, \
             patch('cogs.deathbattle.asyncio.sleep', new_callable=AsyncMock):
            await ctx.command.invoke(ctx)

        ctx.send.assert_awaited_once()
        message = ctx.send.return_value
        final = message.edit.await_args.kwargs['embed']
        self.assertIn('Sol', final.title)
        self.assertIn('Luna huye', final.description)
        self.assertEqual([f.value for f in final.fields], ['10/100 PV', '32/100 PV'])
        self.assertEqual(self.history.documents[500]['winner']['key'], 'name:sol')
        self.assertEqual(self.history.documents[500]['loser']['key'], 'name:luna')
        pool, = choose.call_args.args
        self.assertCountEqual(pool, ('😆', '😂', '🤣', '😹', '🐔'))
        message.add_reaction.assert_awaited_once_with(pool[-1])

    async def test_ko_persiste_con_scope_de_guild(self):
        avatar = Mock()
        avatar.replace.return_value.read = AsyncMock(return_value=b'')
        member = SimpleNamespace(id=123, display_name='Friday', display_avatar=avatar)
        guild = SimpleNamespace(id=99)
        ctx = await self.context('y deathbattle "Mago Lunar" <@!123>', [member], guild=guild)
        ctx.send.return_value.edit = AsyncMock()
        with patch('cogs.deathbattle.asyncio.sleep', new_callable=AsyncMock):
            await ctx.command.invoke(ctx)

        self.assertEqual(len(self.history.updates), 1)
        document = self.history.updates[0][1]['$setOnInsert']
        self.assertEqual(document['scope'], 'guild:99')

    async def test_combate_interrumpido_no_registra_historial(self):
        ctx = await self.context('y battle A B')

        async def edit(**kwargs):
            raise RuntimeError('mensaje eliminado')

        ctx.send.return_value.edit = edit
        with patch('cogs.deathbattle.asyncio.sleep', new_callable=AsyncMock):
            with self.assertRaises(commands.CommandInvokeError):
                await ctx.command.invoke(ctx)
        self.assertEqual(self.history.updates, [])
        self.assertEqual(self.history.documents, {})

    async def test_winrate_del_autor_con_conteos_mixtos(self):
        for number in range(2):
            self.record_fight(f'w{number}', 'dm:7', 'user:42', 'user:123')
        for number in range(8):
            self.record_fight(f'l{number}', 'dm:7', 'user:123', 'user:42')

        ctx = await self.context('y winrate')
        await self.bot.get_command('winrate').invoke(ctx)

        ctx.send.assert_awaited_once()
        self.assert_winrate(self.sent_text(ctx), wins=2, losses=8)

    async def test_winrate_por_mencion(self):
        self.record_fight('a', 'dm:7', 'user:123', 'user:42', winner_name='Friday')
        member = SimpleNamespace(id=123, display_name='Friday')
        ctx = await self.context('y winrate <@!123>', [member])
        await self.bot.get_command('winrate').invoke(ctx)

        ctx.send.assert_awaited_once()
        self.assert_winrate(self.sent_text(ctx), wins=1, losses=0)

    async def test_winrate_por_nombre_entre_comillas(self):
        self.record_fight('a', 'dm:7', 'name:mago lunar', 'user:42', winner_name='Mago Lunar')
        self.record_fight('b', 'dm:7', 'user:42', 'name:mago lunar', loser_name='Mago Lunar')

        ctx = await self.context('y winrate "Mago Lunar"')
        await self.bot.get_command('winrate').invoke(ctx)

        ctx.send.assert_awaited_once()
        self.assert_winrate(self.sent_text(ctx), wins=1, losses=1)

    async def test_winrate_aisla_por_scope(self):
        for number in range(5):
            self.record_fight(f'g{number}', 'guild:99', 'user:42', 'user:123')
        self.record_fight('d0', 'dm:7', 'user:42', 'user:123')

        guild_ctx = await self.context('y winrate', guild=SimpleNamespace(id=99))
        await self.bot.get_command('winrate').invoke(guild_ctx)
        self.assert_winrate(self.sent_text(guild_ctx), wins=5, losses=0)

        dm_ctx = await self.context('y winrate')
        dm_ctx.send = AsyncMock()
        await self.bot.get_command('winrate').invoke(dm_ctx)
        dm_ctx.send.assert_awaited_once()
        self.assert_winrate(self.sent_text(dm_ctx), wins=1, losses=0)

    async def test_winrate_sin_peleas_avisa(self):
        ctx = await self.context('y winrate')
        await self.bot.get_command('winrate').invoke(ctx)

        ctx.send.assert_awaited_once()
        text = self.sent_text(ctx)
        self.assertTrue(text)
        self.assertNotRegex(text, r'\d+\.\d\s*%')
