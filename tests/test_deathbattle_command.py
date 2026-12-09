import asyncio
import random
import re
import unittest
from datetime import datetime, timezone
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.ext import commands
from PIL import Image
from deathbattle import Turn, simulate_battle
from pymongo.errors import PyMongoError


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
    - aggregate([{'$match': ...}, {'$group': ...}, {'$sort': ...}])
    """

    def __init__(self):
        self.documents = {}
        self.updates = []
        self.queries = []
        self.aggregations = []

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

    def aggregate(self, pipeline):
        """Ejecuta el pipeline acotado usado por `toppeleas` sobre los documentos."""
        self.aggregations.append([dict(stage) for stage in pipeline])
        documents = [dict(document) for document in self.documents.values()]
        for stage in pipeline:
            operation, spec = next(iter(stage.items()))
            if operation == '$match':
                documents = [document for document in documents if all(
                    (key in document) == expected['$exists']
                    if isinstance(expected, dict) and '$exists' in expected
                    else _dig(document, key) == expected
                    for key, expected in spec.items())]
            elif operation == '$group':
                documents = self._group(documents, spec)
            elif operation == '$sort':
                for key, direction in reversed(list(spec.items())):
                    documents.sort(key=lambda document, k=key: document[k],
                                    reverse=direction < 0)
            else:
                raise AssertionError(f'Etapa de agregación no soportada: {operation}')
        return iter(documents)

    @staticmethod
    def _group(documents, spec):
        identity = spec['_id']
        buckets = {}
        for document in documents:
            key = (tuple((alias, _dig(document, path[1:])) for alias, path in identity.items())
                   if isinstance(identity, dict) else _dig(document, identity[1:]))
            buckets.setdefault(key, []).append(document)
        rows = []
        for key, members in buckets.items():
            row = {'_id': dict(key) if isinstance(identity, dict) else key}
            for field, expression in spec.items():
                if field == '_id':
                    continue
                if isinstance(expression, dict) and '$first' in expression:
                    row[field] = _dig(members[0], expression['$first'][1:])
                elif expression == {'$sum': 1}:
                    row[field] = len(members)
                else:
                    raise AssertionError(f'Expresión de grupo no soportada: {expression}')
            rows.append(row)
        return rows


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

    async def test_una_mencion_enfrenta_al_autor_con_el_usuario_mencionado(self):
        rival = SimpleNamespace(id=123, display_name='Martina')
        ctx = await self.context('y pelea <@123>', [rival])
        with patch('cogs.deathbattle.read_avatar', new=AsyncMock(return_value=None)), \
             patch('cogs.deathbattle.asyncio.sleep', new_callable=AsyncMock):
            await ctx.command.invoke(ctx)

        fields = ctx.send.call_args.kwargs['embed'].fields
        self.assertEqual([field.name for field in fields], ['Ernesto', 'Martina'])
        result = self.history.documents[ctx.message.id]
        self.assertEqual({result['winner']['key'], result['loser']['key']}, {'user:42', 'user:123'})

    async def test_una_automencion_no_inicia_combate(self):
        ctx = await self.context('y pelea <@!42>', [SimpleNamespace(id=42, display_name='Ernesto')])
        await ctx.command.invoke(ctx)
        ctx.send.assert_awaited_once_with('Elige dos rivales distintos.')
        self.assertEqual(self.history.updates, [])

    async def test_entradas_invalidas_no_inician_combate(self):
        for args in ('', 'Solo', '<@123>', 'Un Nombre Dragón', 'Luna luna', '<@123> Dragón'):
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
        rival = SimpleNamespace(id=123, display_name='Martina', bot=False)
        ctx = await self.context('y pelea <@123>', [rival])

        async def edit(**kwargs):
            raise RuntimeError('mensaje eliminado')

        ctx.send.return_value.edit = edit
        turn = Turn(0, (40, 0), 12, '{a} golpea a {d}')
        with patch('cogs.deathbattle.simulate_battle', return_value=[turn]), \
             patch('cogs.deathbattle.read_avatar', new=AsyncMock(return_value=None)), \
             patch('cogs.deathbattle.asyncio.sleep', new_callable=AsyncMock):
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

    async def test_toppeleas_pagina_el_ranking_ordenado_y_desempatado_por_clave(self):
        for number in range(3):
            self.record_fight(f't{number}', 'dm:7', 'user:42', 'user:77',
                              winner_name='Ernesto')
        for number in range(2):
            self.record_fight(f'b{number}', 'dm:7', 'name:bruja', 'user:77',
                              winner_name='Bruja')
        for number in range(2):
            self.record_fight(f'a{number}', 'dm:7', 'name:alquimista', 'user:77',
                              winner_name='Alquimista')
        for number in range(200, 209):
            self.record_fight(f's{number}', 'dm:7', f'user:{number}', 'user:77',
                              winner_name=f'R{number}')

        ctx = await self.context('y top')
        self.assertEqual(ctx.command.name, 'top')
        self.assertIs(ctx.command, self.bot.get_command('toppeleas'))
        await ctx.command.invoke(ctx)

        ctx.send.assert_awaited_once()
        embed = ctx.send.call_args.kwargs['embed']
        self.assertIn('Death Battle', embed.title)
        lines = embed.description.splitlines()
        self.assertEqual(len(lines), 10)
        self.assertIn('🥇', lines[0])
        self.assertIn('Ernesto', lines[0])
        self.assertIn('3 victorias', lines[0])
        self.assertIn('Alquimista', lines[1])
        self.assertIn('Bruja', lines[2])
        self.assertIn('2 victorias', lines[1])
        for position, number in enumerate(range(200, 207), 3):
            self.assertIn(f'R{number}', lines[position])
        text = embed.description
        self.assertNotIn('R207', text)
        self.assertNotIn('R208', text)
        self.assertEqual(embed.footer.text, 'Página 1 de 2')
        view = ctx.send.call_args.kwargs['view']
        siguiente = next(button for button in view.children if button.label == 'Siguiente')
        interaction = SimpleNamespace(user=ctx.author, response=AsyncMock())
        await siguiente.callback(interaction)
        second = interaction.response.edit_message.await_args.kwargs['embed']
        self.assertEqual(second.description.splitlines(), ['🏅 R207: 1 victoria', '🏅 R208: 1 victoria'])
        self.assertEqual(second.footer.text, 'Página 2 de 2')
        match, group, sort = self.history.aggregations[0]
        self.assertEqual(match, {'$match': {'scope': 'dm:7'}})
        self.assertEqual(group['$group']['_id'], '$winner.key')
        self.assertEqual(sort, {'$sort': {'wins': -1, '_id': 1}})

    async def test_toppeleas_agrupa_por_clave_y_usa_nombre_almacenado(self):
        self.record_fight('a', 'dm:7', 'user:123', 'user:42', winner_name='Friday')
        self.record_fight('b', 'dm:7', 'user:123', 'user:42', winner_name='Friday Renombrado')
        self.record_fight('c', 'dm:7', 'name:mago lunar', 'user:42', winner_name='Mago Lunar')

        ctx = await self.context('y toppeleas')
        await ctx.command.invoke(ctx)

        ctx.send.assert_awaited_once()
        text = ctx.send.call_args.kwargs['embed'].description
        lines = text.splitlines()
        self.assertEqual(len(lines), 2)
        friday, = [line for line in lines if 'Friday' in line]
        self.assertIn('2 victorias', friday)
        self.assertNotIn('Renombrado', text)
        self.assertIn('Mago Lunar', text)

    async def test_toppeleas_aisla_por_scope(self):
        self.record_fight('g0', 'guild:99', 'user:42', 'user:123', winner_name='Ernesto')
        self.record_fight('d0', 'dm:7', 'user:123', 'user:42', winner_name='Friday')

        guild_ctx = await self.context('y toppeleas', guild=SimpleNamespace(id=99))
        await self.bot.get_command('toppeleas').invoke(guild_ctx)
        guild_text = guild_ctx.send.call_args.kwargs['embed'].description
        self.assertIn('Ernesto', guild_text)
        self.assertNotIn('Friday', guild_text)

        dm_ctx = await self.context('y toppeleas')
        dm_ctx.send = AsyncMock()
        await self.bot.get_command('toppeleas').invoke(dm_ctx)
        dm_text = dm_ctx.send.call_args.kwargs['embed'].description
        self.assertIn('Friday', dm_text)
        self.assertNotIn('Ernesto', dm_text)

    async def test_toppeleas_sin_peleas_avisa(self):
        ctx = await self.context('y toppeleas')
        await self.bot.get_command('toppeleas').invoke(ctx)

        ctx.send.assert_awaited_once()
        text = self.sent_text(ctx)
        self.assertTrue(text)
        self.assertNotIn('🥇', text)
        self.assertNotRegex(text, r'\d+\s+victoria')

    async def test_toppeleas_escapa_nombres(self):
        self.record_fight('a', 'dm:7', 'name:mago **lunar**', 'user:42',
                          winner_name='Mago **Lunar**')

        ctx = await self.context('y toppeleas')
        await ctx.command.invoke(ctx)

        ctx.send.assert_awaited_once()
        text = ctx.send.call_args.kwargs['embed'].description
        self.assertIn('Mago \\*\\*Lunar\\*\\*', text)
        self.assertNotIn('Mago **Lunar**', text)
        allowed = ctx.send.call_args.kwargs['allowed_mentions']
        self.assertIs(allowed.everyone, False)

    async def test_toppeleas_error_de_consulta_avisa(self):
        self.record_fight('a', 'dm:7', 'user:42', 'user:123')
        self.history.aggregate = Mock(side_effect=PyMongoError('fallo de conexión'))

        ctx = await self.context('y toppeleas')
        await self.bot.get_command('toppeleas').invoke(ctx)

        ctx.send.assert_awaited_once()
        self.assertIn('No pude consultar el historial', self.sent_text(ctx))

    async def finish_duel(self, message_id, *, winner=0, fled=False, channel=7,
                          args='<@123>', bot_rival=False):
        rival = SimpleNamespace(id=123, display_name='Martina', bot=bot_rival)
        other = SimpleNamespace(id=456, display_name='Leo', bot=False)
        ctx = await self.context('y pelea ' + args, [rival, other], guild=SimpleNamespace(id=99))
        ctx.message.id = message_id
        ctx.channel.id = channel
        ctx.author.bot = False
        hp = [40, 40]
        hp[1 - winner] = 5 if fled else 0
        turn = Turn(winner, tuple(hp), 12, '{a} golpea a {d}', defender_fled=fled)
        with patch('cogs.deathbattle.simulate_battle', return_value=[turn]), \
             patch('cogs.deathbattle.read_avatar', new=AsyncMock(return_value=None)), \
             patch('cogs.deathbattle.render_battle_card', side_effect=lambda *a, **kw: BytesIO(b'card')), \
             patch('cogs.deathbattle.asyncio.sleep', new_callable=AsyncMock):
            await ctx.command.invoke(ctx)
        # La recompensa debe aparecer en el tablero existente, no en otro mensaje.
        ctx.send.assert_awaited_once()
        return str(ctx.send.return_value.edit.await_args.kwargs['embed'].to_dict())

    async def level_text(self, args='', guild_id=99, mentions=()):
        guild = SimpleNamespace(id=guild_id) if guild_id is not None else None
        ctx = await self.context(('y nivel ' + args).strip(), mentions, guild=guild)
        await ctx.command.invoke(ctx)
        ctx.send.assert_awaited_once()
        return self.sent_text(ctx)

    async def test_nivel_premia_a_quien_recibe_el_desafio_incluso_por_huida(self):
        result = await self.finish_duel(1, winner=1, fled=True)
        self.assertIn('+100 XP', result)
        self.assertRegex(result.lower(), r'nivel 2\b')
        self.assertRegex((await self.level_text()).lower(), r'nivel 1\b')
        renamed = SimpleNamespace(id=123, display_name='Luna', bot=False)
        text = await self.level_text('<@!123>', mentions=[renamed])
        self.assertIn('Luna', text)
        self.assertRegex(text.lower(), r'nivel 2\b')
        for scope in [100, None]:
            self.assertRegex((await self.level_text('<@123>', scope, [renamed])).lower(), r'nivel 1\b')

    async def test_limite_utc_cruza_canales_y_no_borra_victorias(self):
        async def finish_on(day, message_id, **kwargs):
            with patch('cogs.deathbattle.datetime', wraps=datetime) as clock:
                clock.now.return_value = datetime(2026, 12, day, tzinfo=timezone.utc)
                return await self.finish_duel(message_id, **kwargs)

        for message_id in [1, 2, 3]:
            self.assertIn('+100 XP', await finish_on(8, message_id))
        fourth = await finish_on(8, 4, channel=8)
        self.assertNotIn('+100 XP', fourth)
        self.assertIn('UTC', fourth)
        self.assertIn('+100 XP', await finish_on(8, 5, args='<@456>'))
        self.assertIn('+100 XP', await finish_on(9, 6))
        self.assertEqual(len(self.history.documents), 6)
        self.assertRegex((await self.level_text()).lower(), r'nivel 5\b')  # 500 XP

    async def test_exhibiciones_historial_antiguo_y_reintentos_no_otorgan_xp_extra(self):
        self.record_fight('old', 'guild:99', 'user:42', 'user:123')
        for message_id, args, bot_rival in [(1, '<@123>', True), (2, '<@123> <@456>', False),
                                             (3, '<@123> Dragón', False)]:
            result = await self.finish_duel(message_id, args=args, bot_rival=bot_rival)
            self.assertNotIn('+100 XP', result)
        self.assertRegex((await self.level_text()).lower(), r'nivel 1\b')
        self.assertIn('+100 XP', await self.finish_duel(4))
        self.assertNotIn('+100 XP', await self.finish_duel(4))
        text = await self.level_text()
        self.assertRegex(text.lower(), r'nivel 2\b')
        self.assertRegex(text, r'\b0\s*/\s*105\b')
        self.assertEqual(len(self.history.documents), 5)

    async def test_ultima_victoria_acredita_solo_el_resto(self):
        for i in range(1979):
            self.record_fight(i, 'guild:99', 'user:42', f'user:{i + 1000}')
            self.history.documents[i]['xp_day'] = '2026-01-01'
        self.assertIn('+55 XP', await self.finish_duel(1980))
        self.assertNotIn('+100 XP', await self.finish_duel(1981))
        text = await self.level_text()
        self.assertRegex(text.lower(), r'nivel 100\b')
        self.assertIn('Inmortal', text)
        self.assertNotIn('101', text)

    async def test_nivel_muestra_progreso_del_tramo_y_xp_restante(self):
        for i in range(10):
            self.record_fight(i, 'guild:99', 'user:42', f'user:{1000 + i}')
            self.history.documents[i]['xp_day'] = '2026-01-01'
        result = await self.finish_duel(999)
        text = await self.level_text()
        for response in (result, text):
            self.assertRegex(response.lower(), r'nivel 10\b')
            self.assertIn('Duelista', response)
            self.assertRegex(response, r'20\s*/\s*185')
        self.assertIn('165', text)

    async def test_nivel_rechaza_personajes_y_bots_sin_consultar_historial(self):
        bot = SimpleNamespace(id=123, display_name='Ybot', bot=True)
        for args, mentions in [('Dragón', []), ('<@123>', [bot]), ('a b', [])]:
            text = await self.level_text(args, mentions=mentions)
            self.assertTrue(text)
            self.assertNotIn('Aspirante', text)
        self.assertEqual(self.history.aggregations, [])

    async def test_no_anuncia_premio_si_no_puede_leer_la_xp(self):
        self.history.aggregate = Mock(side_effect=PyMongoError('sin conexión'))
        with self.assertLogs('cogs.deathbattle', level='ERROR'):
            result = await self.finish_duel(1)
            text = await self.level_text()
        self.assertNotIn('+100 XP', result)
        self.assertNotIn('Aspirante', text)
        self.assertIn('xp_day', self.history.documents[1])

    async def test_victorias_simultaneas_en_canales_distintos_comparten_cupo(self):
        rival = SimpleNamespace(id=123, display_name='Martina', bot=False)
        contexts = [await self.context('y pelea <@123>', [rival], guild=SimpleNamespace(id=99))
                    for _ in range(4)]
        for i, ctx in enumerate(contexts):
            ctx.message.id = 200 + i
            ctx.channel.id = 7 + i
            ctx.author.bot = False
        turn = Turn(0, (40, 0), 12, '{a} golpea a {d}')
        with patch('cogs.deathbattle.simulate_battle', return_value=[turn]), \
             patch('cogs.deathbattle.read_avatar', new=AsyncMock(return_value=None)), \
             patch('cogs.deathbattle.render_battle_card', side_effect=lambda *a, **kw: BytesIO(b'card')), \
             patch('cogs.deathbattle.asyncio.sleep', new_callable=AsyncMock):
            await asyncio.gather(*(ctx.command.invoke(ctx) for ctx in contexts))
        outcomes = [str(ctx.send.return_value.edit.await_args.kwargs['embed'].to_dict())
                    for ctx in contexts]
        self.assertEqual(sum('+100 XP' in text for text in outcomes), 3)
        self.assertEqual(sum('UTC' in text for text in outcomes), 1)
        self.assertEqual(len(self.history.documents), 4)
