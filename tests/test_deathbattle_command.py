import asyncio
import random
import re
import unittest
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.ext import commands
from PIL import Image
from deathbattle import Turn, simulate_battle
from deathbattle_levels import WIN_XP, progress
from deathbattle_profiles import BATTLE_CLASSES, class_offer
from cogs.deathbattle import DeathBattle
from pymongo.errors import PyMongoError

# Referencia al método real antes de que asyncSetUp lo parchee.
REAL_CV_DROP_ROLL = DeathBattle.cv_drop_roll


def ko_turns():
    """Combate determinista de tres turnos que termina en KO (gana el rival 0)."""
    return [Turn(0, (100, 90), 10, '{a} golpea a {d}'),
            Turn(1, (90, 90), 10, '{d} responde a {a}'),
            Turn(0, (90, 0), 90, '{a} remata a {d}')]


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
    - find_one({'poster_id': ...}, {'combat_log': 1})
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

    def find(self, query, fields, *, sort):
        rows = [row for row in self.documents.values()
                if row['scope'] == query['scope'] and any(
                    all(_dig(row, k) == v for k, v in clause.items()) for clause in query['$or'])]
        return reversed(rows) if sort[0][1] == -1 else iter(rows)

    def count_documents(self, filter):
        self.queries.append(dict(filter))
        return sum(1 for document in self.documents.values()
                   if all(_dig(document, key) == expected
                          for key, expected in filter.items()))

    def find_one(self, filter, projection=None):
        """Consulta puntual por campos planos (p. ej. poster_id), opcionalmente
        con proyección de campos al estilo Mongo (siempre incluye _id)."""
        self.queries.append((dict(filter),
                             dict(projection) if projection is not None else None))
        for doc_id, document in self.documents.items():
            if all(document.get(key) == expected
                   for key, expected in filter.items()):
                if projection is None:
                    return dict(document)
                projected = {'_id': doc_id}
                projected.update({key: document[key]
                                   for key in projection if key in document})
                return projected
        return None

    @staticmethod
    def _matches(document, key, expected):
        """Evalúa una condición de $match: igualdad, $exists o $ne."""
        if isinstance(expected, dict):
            if '$exists' in expected:
                return (key in document) == expected['$exists']
            if '$ne' in expected:
                return _dig(document, key) != expected['$ne']
            raise AssertionError(f'Operador de filtro no soportado: {expected}')
        return _dig(document, key) == expected

    def aggregate(self, pipeline):
        """Ejecuta el pipeline acotado usado por `toppeleas` y por la
        inicialización del campeonato sobre los documentos (con su `_id` real,
        para que $ne pueda excluir la pelea recién insertada)."""
        self.aggregations.append([dict(stage) for stage in pipeline])
        documents = [dict(document, _id=doc_id)
                     for doc_id, document in self.documents.items()]
        for stage in pipeline:
            operation, spec = next(iter(stage.items()))
            if operation == '$match':
                documents = [document for document in documents if all(
                    self._matches(document, key, expected)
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


CHAMPION_ROLE_NAME = '🇨🇱 campeón chileno'


class FakeChampionsCollection:
    """Doble en memoria de la colección Mongo bot.deathbattle_champions.

    Reproduce la forma de uso acordada (un documento por guild):
    - find_one({'_id': guild.id})
    - update_one({'_id': guild.id}, {'$set': {...}}, upsert=True)
      con campos user_id, crowned_at (datetime UTC o ausente) y streak
      ({'challenger_id': ..., 'wins': ...} o None).
    """

    def __init__(self):
        self.documents = {}
        self.updates = []
        self.queries = []

    def find_one(self, filter):
        self.queries.append(dict(filter))
        document = self.documents.get(filter['_id'])
        return dict(document) if document is not None else None

    def update_one(self, filter, update, upsert=False):
        self.updates.append((dict(filter), dict(update), upsert))
        doc_id = filter['_id']
        if doc_id not in self.documents:
            if not upsert:
                return SimpleNamespace(matched_count=0, upserted_id=None)
            self.documents[doc_id] = {}
        self.documents[doc_id].update(update['$set'])
        return SimpleNamespace(matched_count=1, upserted_id=doc_id)


class FakeRole:
    """Doble de rol de Discord con la lista de miembros que lo ostentan."""

    def __init__(self, name):
        self.name = name
        self.members = []


def fake_member(id, display_name, name=None, bot=False):
    """Miembro (humano por defecto) con add_roles/remove_roles que
    sincronizan role.members, como lo haría Discord."""
    member = SimpleNamespace(id=id, display_name=display_name,
                             name=name if name is not None else display_name,
                             bot=bot, display_avatar=SimpleNamespace(url=f'https://cdn.example/{id}.png'))
    member.add_roles = AsyncMock(side_effect=_grant(member))
    member.remove_roles = AsyncMock(side_effect=_revoke(member))
    return member


def _grant(member):
    async def add_roles(*roles, **kwargs):
        for role in roles:
            if member not in role.members:
                role.members.append(member)
    return add_roles


def _revoke(member):
    async def remove_roles(*roles, **kwargs):
        for role in roles:
            if member in role.members:
                role.members.remove(member)
    return remove_roles


class FakeGuild:
    """Doble de guild con create_role, fetch_roles, get_member, roles y
    miembros reales registrados en el fixture."""

    def __init__(self, id=99, members=()):
        self.id = id
        self._members = {}
        for member in members:
            self.add(member)
        self.roles = []
        self.created_roles = []
        self.create_role = AsyncMock(side_effect=self._create_role)

    def add(self, member):
        self._members[member.id] = member
        return member

    def _create_role(self, *args, **kwargs):
        name = kwargs.get('name', args[0] if args else None)
        role = FakeRole(name)
        self.roles.append(role)
        self.created_roles.append((name, kwargs))
        return role

    async def fetch_roles(self):
        """Consulta de roles: devuelve la lista actual del guild."""
        return list(self.roles)

    def get_member(self, user_id):
        return self._members.get(user_id)

    def champion_role(self):
        """Rol del campeón presente en el guild (o None si no existe)."""
        return next((role for role in self.roles
                     if role.name == CHAMPION_ROLE_NAME), None)


class DeathBattleCommandTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = commands.Bot(command_prefix='y ', intents=discord.Intents.none())
        await self.bot.__aenter__()
        self.addAsyncCleanup(self.bot.close)
        self.history = FakeHistoryCollection()
        self.bot.deathbattle_history = self.history  # Se inyecta antes de cargar la extensión.
        self.champions = FakeChampionsCollection()
        self.bot.deathbattle_champions = self.champions
        self.signatures = self.bot.deathbattle_signatures = Mock()
        self.signatures.find.return_value = []
        self.signatures.find_one.return_value = None
        await self.bot.load_extension('cogs.deathbattle')
        self.bot._connection.user = SimpleNamespace(id=1)
        self.bot.fetch_user = AsyncMock(side_effect=lambda uid: fake_member(uid, str(uid)))
        # Las pruebas de KO usan un duelo reproducible.
        self.enterContext(patch('cogs.deathbattle.simulate_battle',
                                side_effect=lambda: simulate_battle(random.Random(0))))
        # El sorteo del Currículum Vitae es aleatorio: se fija en "sin premio"
        # para que no altere los anuncios esperados por las demás pruebas.
        self.enterContext(patch('cogs.deathbattle.DeathBattle.cv_drop_roll',
                                return_value=False))

    def guild(self, id=99, members=()):
        """Doble de guild con roles y miembros reales para el campeonato."""
        return FakeGuild(id=id, members=members)

    async def context(self, text, mentions=(), guild=None, author=None):
        author = fake_member(42, 'Ernesto') if author is None else author
        message = SimpleNamespace(content=text, mentions=mentions, guild=guild, attachments=[],
                                  id=500, author=author,
                                  channel=SimpleNamespace(id=7), _state=self.bot._connection)
        if isinstance(guild, FakeGuild):
            # El autor y las menciones son miembros actuales del guild.
            guild._members.setdefault(author.id, author)
            for mention in mentions:
                if getattr(mention, 'id', None) is not None:
                    guild._members.setdefault(mention.id, mention)
        ctx = await self.bot.get_context(message)
        ctx.send = AsyncMock()
        return ctx

    def sent_text(self, ctx):
        call = ctx.send.call_args
        return call.args[0] if call.args else call.kwargs.get('content', '')

    def assert_given_role(self, member, role):
        """El miembro recibió el rol (con cualquier razón) en alguna llamada."""
        self.assertTrue(any(call.args == (role,)
                            for call in member.add_roles.await_args_list),
                        f'{member.display_name} no recibió el rol {role.name}')

    def assert_revoked_role(self, member, role):
        """El miembro perdió el rol (con cualquier razón) en alguna llamada."""
        self.assertTrue(any(call.args == (role,)
                            for call in member.remove_roles.await_args_list),
                        f'{member.display_name} no perdió el rol {role.name}')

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

    async def test_duelo_narrado_con_mencion_y_personaje_entre_corchetes(self):
        avatar = Mock()
        avatar.replace.return_value.read = AsyncMock(return_value=b'')
        member = SimpleNamespace(id=123, display_name='Friday', display_avatar=avatar)
        ctx = await self.context('y deathbattle <Mago Lunar> <@!123>', [member])
        self.assertIs(ctx.command, self.bot.get_command('battle'))
        self.assertIs(self.bot.get_command('pelea'), ctx.command)
        edits = AsyncMock()
        ctx.send.return_value.edit = edits
        with patch('cogs.deathbattle.simulate_battle', return_value=ko_turns()), \
             patch('cogs.deathbattle.asyncio.sleep', new_callable=AsyncMock):
            await ctx.command.invoke(ctx)

        start = ctx.send.call_args.kwargs
        self.assertEqual(start['file'].filename, 'deathbattle.png')
        self.assertEqual([f.name for f in start['embed'].fields], ['Mago Lunar', 'Friday'])
        self.assertEqual([f.value for f in start['embed'].fields], ['100/100 PV'] * 2)
        avatar.replace.return_value.read.assert_awaited_once()
        ctx.send.assert_awaited_once()
        all_edits = [call.kwargs['embed'] for call in edits.await_args_list]
        turn_edits = [embed for embed in all_edits if embed.title.startswith('⚔️ Turno')]
        self.assertEqual(len(turn_edits), 2)
        for number, embed in enumerate(turn_edits, 1):
            self.assertIn(f'Turno {number}', embed.title)
            self.assertTrue(embed.description)
            self.assertNotIn('0/100 PV', [f.value for f in embed.fields])
        closing = all_edits[-1]
        winner, = [f.name for f in closing.fields if f.value != '0/100 PV']
        self.assertIn(winner, closing.title)
        self.assertIn(f'Turno {len(ko_turns())}', closing.description)
        self.assertIn('Historial cara a cara: Mago Lunar 1 – 0 Friday', closing.description)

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

        async def edit(*, embed, attachments=None, view=None):
            if attachments is not None:
                self.assertEqual(len(attachments), 1)
                capture(attachments[0], embed)
            else:
                self.assertIsNone(attachments)

        message = SimpleNamespace(id=1000, edit=AsyncMock(side_effect=edit))

        async def send(*, file, embed, allowed_mentions):
            capture(file, embed)
            return message

        ctx.send.side_effect = send
        with patch('cogs.deathbattle.simulate_battle', return_value=ko_turns()), \
             patch('cogs.deathbattle.asyncio.sleep', new_callable=AsyncMock):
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

    async def test_reaccion_de_victoria_solo_para_su_cuenta_y_con_emoji_disponible(self):
        carry = SimpleNamespace(name='CARRY')
        comunismo = SimpleNamespace(name='5munismo')
        guild = self.guild()
        for user_id, wins, emojis, expected in [
            (121417708469223428, True, [comunismo, carry], carry),
            (343505884862873601, True, [carry, comunismo], comunismo),
            (343505884862873601, False, [comunismo], None),
            (343505884862873601, True, [carry], None),
            (123, True, [carry, comunismo], None),
        ]:
            with self.subTest(user_id=user_id, wins=wins, emojis=emojis):
                member = fake_member(user_id, 'Martina')
                mention = f'<@{member.id}>'
                rivals = f'{mention} <Dragón>' if wins else f'<Dragón> {mention}'
                guild.emojis = emojis
                ctx = await self.context(f'y pelea {rivals}', [member], guild=guild)
                with patch('cogs.deathbattle.read_avatar', new=AsyncMock(return_value=None)), \
                     patch('cogs.deathbattle.simulate_battle', return_value=ko_turns()), \
                     patch('cogs.deathbattle.asyncio.sleep', new_callable=AsyncMock):
                    await ctx.command.invoke(ctx)
                reaction = ctx.send.return_value.add_reaction
                if expected is not None:
                    reaction.assert_awaited_once_with(expected)
                else:
                    reaction.assert_not_awaited()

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

    async def test_un_personaje_entre_corchetes_enfrenta_al_autor(self):
        ctx = await self.context('y pelea <Dragón Oscuro>')
        with patch('cogs.deathbattle.read_avatar', new=AsyncMock(return_value=None)), \
             patch('cogs.deathbattle.asyncio.sleep', new_callable=AsyncMock):
            await ctx.command.invoke(ctx)

        fields = ctx.send.call_args.kwargs['embed'].fields
        self.assertEqual([field.name for field in fields], ['Ernesto', 'Dragón Oscuro'])
        result = self.history.documents[ctx.message.id]
        self.assertEqual({result['winner']['key'], result['loser']['key']},
                         {'user:42', 'name:dragón oscuro'})

    async def test_dos_personajes_con_espacios_sin_comillas(self):
        ctx = await self.context('y pelea <Mago Lunar> <Señor Dragón>')
        with patch('cogs.deathbattle.read_avatar', new=AsyncMock(return_value=None)), \
             patch('cogs.deathbattle.asyncio.sleep', new_callable=AsyncMock):
            await ctx.command.invoke(ctx)

        fields = ctx.send.call_args.kwargs['embed'].fields
        self.assertEqual([field.name for field in fields], ['Mago Lunar', 'Señor Dragón'])
        result = self.history.documents[ctx.message.id]
        self.assertEqual({result['winner']['key'], result['loser']['key']},
                         {'name:mago lunar', 'name:señor dragón'})

    async def test_una_automencion_no_inicia_combate(self):
        ctx = await self.context('y pelea <@!42>', [SimpleNamespace(id=42, display_name='Ernesto')])
        await ctx.command.invoke(ctx)
        ctx.send.assert_awaited_once_with('Elige dos rivales distintos.')
        self.assertEqual(self.history.updates, [])

    async def test_pelea_slash(self):
        ctx = await self.context('y pelea')
        command = ctx.command
        self.assertEqual([(p.name, p.required) for p in command.app_command.parameters],
                         [('p1', True), ('p2', False)])
        ctx.interaction = Mock()
        with patch.object(command.cog, '_fight', new_callable=AsyncMock) as fight:
            await command.callback(command.cog, ctx, p1='<Luna>')
            self.assertEqual(fight.await_args.kwargs['names'], ('Ernesto', 'Luna'))
            await command.callback(command.cog, ctx, p1='<Luna>', p2='<Sol>')
            self.assertEqual(fight.await_args.kwargs['names'], ('Luna', 'Sol'))

    async def test_pelea_sin_rivales(self):
        ctx = await self.context('y battle')
        with self.assertRaises(commands.MissingRequiredArgument) as error:
            await ctx.command.invoke(ctx)
        await ctx.command.cog.battle_error(ctx, error.exception)
        ctx.send.assert_awaited_once()

    async def test_entradas_invalidas_no_inician_combate(self):
        rival = SimpleNamespace(id=123, display_name='Martina')
        cases = [
            ('Solo', ()),                      # Nombre suelto sin corchetes.
            ('Un Nombre Dragón', ()),           # Nombres sueltos con espacios.
            ('Luna luna', ()),
            ('<@123>', ()),                    # Mención que no viene en el mensaje.
            ('<@999>', (rival,)),              # Mención de un id no mencionado.
            ('<@123> Dragón', (rival,)),        # Mixto: mención + nombre suelto.
            ('Dragón <@123>', (rival,)),       # Mixto: nombre suelto + mención.
            ('<Luna> Sol', ()),                # Mixto: personaje + nombre suelto.
            ('"<Mago Lunar>" <@!123>', (rival,)),  # Personaje entrecomillado ya no vale.
            ('<Mago Lunar', ()),               # Corchete sin cerrar.
            ('Mago Lunar>', ()),               # Cierre sin apertura.
            ('<>', ()),                        # Personaje vacío.
            ('<   >', ()),                     # Personaje de solo espacios.
            ('<A> <B> <C>', ()),               # Tres rivales.
            ('<Mago Lunar> <@999>', ()),       # Segundo rival con mención inválida.
            ('<@123> <@123>', (rival,)),       # La misma mención dos veces.
        ]
        for args, mentions in cases:
            with self.subTest(args=args):
                ctx = await self.context(('y battle ' + args).strip(), mentions)
                await ctx.command.invoke(ctx)
                ctx.send.assert_awaited_once()
                self.assertTrue(ctx.send.call_args.args[0])
                self.assertNotIn('file', ctx.send.call_args.kwargs)
        self.assertEqual(self.history.updates, [])

    async def test_canal_ocupado_se_libera_aun_si_se_borra_el_mensaje(self):
        ctx = await self.context('y battle <A> <B>')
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
                other = await self.context('y battle <C> <D>')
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
        ctx = await self.context('y deathbattle <Mago Lunar> <@!123>', [member])
        edits = AsyncMock()
        ctx.send.return_value.edit = edits
        with patch('cogs.deathbattle.simulate_battle', return_value=ko_turns()), \
             patch('cogs.deathbattle.asyncio.sleep', new_callable=AsyncMock):
            await ctx.command.invoke(ctx)

        self.assertEqual(len(self.history.updates), 1)
        filter, update, upsert = self.history.updates[0]
        self.assertEqual(filter, {'_id': 500})
        self.assertTrue(upsert)
        document = update['$setOnInsert']
        self.assertEqual(document['scope'], 'dm:7')
        self.assertIn('finished_at', document)
        self.assertEqual(document['final'], 'ko')
        self.assertEqual(document['turns'], len(ko_turns()))

        final = edits.await_args_list[-1].kwargs['embed']
        winner_name, = [f.name for f in final.fields if f.value != '0/100 PV']
        loser_name, = [f.name for f in final.fields if f.value == '0/100 PV']
        self.assertIn(winner_name, final.title)
        self.assertIn('Historial cara a cara', final.description)
        keys = {'Mago Lunar': 'name:mago lunar', 'Friday': 'user:123'}
        self.assertEqual(document['winner'], {'key': keys[winner_name], 'name': winner_name})
        self.assertEqual(document['loser'], {'key': keys[loser_name], 'name': loser_name})
        self.assertEqual(self.history.documents[500], document)
        ctx.send.return_value.add_reaction.assert_not_awaited()

    async def test_huida_anuncia_y_registra_al_ganador_con_una_reaccion(self):
        ctx = await self.context('y pelea <Luna> <Sol>')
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
        self.assertEqual(self.history.documents[500]['final'], 'huida')
        self.assertEqual(self.history.documents[500]['turns'], 1)
        self.assertIn('Historial cara a cara: Luna 0 – 1 Sol', final.description)
        pool, = choose.call_args.args
        self.assertCountEqual(pool, ('😆', '😂', '🤣', '😹', '🐔'))
        message.add_reaction.assert_awaited_once_with(pool[-1])

    async def test_ko_persiste_con_scope_de_guild(self):
        avatar = Mock()
        avatar.replace.return_value.read = AsyncMock(return_value=b'')
        member = SimpleNamespace(id=123, display_name='Friday', display_avatar=avatar)
        guild = self.guild()
        ctx = await self.context('y deathbattle <Mago Lunar> <@!123>', [member], guild=guild)
        ctx.send.return_value.edit = AsyncMock()
        with patch('cogs.deathbattle.simulate_battle', return_value=ko_turns()), \
             patch('cogs.deathbattle.asyncio.sleep', new_callable=AsyncMock):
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

        guild_ctx = await self.context('y winrate', guild=self.guild())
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
            self.record_fight(f'b{number}', 'dm:7', 'user:32', 'user:77',
                              winner_name='Bruja')
        for number in range(2):
            self.record_fight(f'a{number}', 'dm:7', 'user:31', 'user:77',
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
        self.assertIn('👑', lines[0])
        self.assertIn('Ernesto', lines[0])
        self.assertIn('3 victorias', lines[0])
        self.assertNotIn('🥇', embed.description)
        for line in lines[1:]:
            self.assertIn('🔴', line)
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
        self.assertEqual(second.description.splitlines(),
                         ['🔴 R207: 1 victoria', '🔴 R208: 1 victoria'])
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
        self.assertEqual(len(lines), 1)
        friday, = [line for line in lines if 'Friday' in line]
        self.assertIn('2 victorias', friday)
        self.assertNotIn('Renombrado', text)
        self.assertNotIn('Mago Lunar', text)
        self.bot.fetch_user.assert_awaited_once_with(123)
        self.assertIn('c', self.history.documents)

    async def test_toppeleas_aisla_por_scope(self):
        self.record_fight('g0', 'guild:99', 'user:42', 'user:123', winner_name='Ernesto')
        self.record_fight('d0', 'dm:7', 'user:123', 'user:42', winner_name='Friday')

        guild_ctx = await self.context('y toppeleas', guild=self.guild())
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
        self.assertNotIn('👑', text)
        self.assertNotRegex(text, r'\d+\s+victoria')

    async def test_toppeleas_escapa_nombres(self):
        self.record_fight('a', 'dm:7', 'user:123', 'user:42',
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

    async def run_top(self, guild, author):
        ctx = await self.context('y top', guild=guild, author=author)
        await self.bot.get_command('top').invoke(ctx)
        return ctx

    async def test_top_en_guild_corona_al_campeon_fijado_por_encima_de_las_victorias(self):
        ernesto = fake_member(42, 'Ernesto')
        martina = fake_member(123, 'Martina')
        guild = self.guild(members=[ernesto, martina])
        self.champions.documents[99] = {'user_id': 123}
        for i in range(5):
            self.record_fight(f'e{i}', 'guild:99', 'user:42', f'user:{900 + i}',
                              winner_name='Ernesto')
        for i in range(2):
            self.record_fight(f'm{i}', 'guild:99', 'user:123', f'user:{910 + i}',
                              winner_name='Martina')
        for i in range(7):
            self.record_fight(f'b{i}', 'guild:99', 'name:bruja', 'user:42',
                              winner_name='Bruja')

        ctx = await self.run_top(guild, ernesto)
        lines = ctx.send.call_args.kwargs['embed'].description.splitlines()
        # Campeona fijada primero aunque others tengan más victorias.
        self.assertIn('👑', lines[0])
        self.assertIn('Martina', lines[0])
        self.assertEqual(len(lines), 2)
        self.assertIn('Ernesto', lines[1])
        # Comportamiento no duplicado: una sola corona y una sola fila por campeona.
        self.assertEqual(sum('👑' in line for line in lines), 1)
        self.assertEqual(sum('Martina' in line for line in lines), 1)
        for line in lines[1:]:
            self.assertIn('🔴', line)
        # Rol exacto creado una sola vez y asignado a la campeona.
        role = guild.champion_role()
        self.assertIsNotNone(role)
        self.assertEqual(role.name, CHAMPION_ROLE_NAME)
        self.assertEqual([name for name, _ in guild.created_roles], [CHAMPION_ROLE_NAME])
        self.assert_given_role(martina, role)
        self.assertEqual(role.members, [martina])

        # Una segunda consulta reutiliza el rol en caché sin duplicarlo.
        await self.run_top(guild, ernesto)
        self.assertEqual(guild.create_role.await_count, 1)
        self.assertEqual([r for r in guild.roles if r.name == CHAMPION_ROLE_NAME], [role])

    async def test_top_en_guild_deriva_al_primer_campeon_del_historial(self):
        ernesto = fake_member(42, 'Ernesto')
        botardo = fake_member(777, 'Botardo', bot=True)
        guild = self.guild(members=[ernesto, botardo])
        # Sin documento de campeón: lideran un personaje, un bot y una cuenta
        # que ya no es miembro; el título va al humano actual mejor clasificado.
        for i in range(7):
            self.record_fight(f'b{i}', 'guild:99', 'name:bruja', 'user:42',
                              winner_name='Bruja')
        for i in range(5):
            self.record_fight(f'z{i}', 'guild:99', 'user:777', 'user:42',
                              winner_name='Botardo')
        for i in range(4):
            self.record_fight(f'p{i}', 'guild:99', 'user:999', 'user:42',
                              winner_name='Partido')
        for i in range(3):
            self.record_fight(f'e{i}', 'guild:99', 'user:42', f'user:{900 + i}',
                              winner_name='Ernesto')

        ctx = await self.run_top(guild, ernesto)
        lines = ctx.send.call_args.kwargs['embed'].description.splitlines()
        self.assertIn('👑', lines[0])
        self.assertIn('Ernesto', lines[0])
        self.assertEqual(sum('👑' in line for line in lines), 1)
        # Los demás quedan ordenados por victorias, sin repetir al campeón.
        self.assertNotIn('Bruja', '\n'.join(lines))
        self.assertNotIn('Botardo', '\n'.join(lines))
        self.assertIn('Partido', lines[1])
        self.assertEqual(sum('Ernesto' in line for line in lines), 1)
        # El título derivado también recibe el rol exacto.
        role = guild.champion_role()
        self.assertEqual(role.name, CHAMPION_ROLE_NAME)
        self.assert_given_role(ernesto, role)
        botardo.add_roles.assert_not_awaited()

    async def test_top_en_dm_con_solo_bots_no_muestra_ranking(self):
        self.record_fight('a', 'dm:7', 'user:1', 'user:42')
        self.record_fight('b', 'dm:7', 'user:777', 'user:42')
        self.bot.fetch_user.side_effect = None
        self.bot.fetch_user.return_value = fake_member(777, 'Botardo', bot=True)

        ctx = await self.context('y top')
        await ctx.command.invoke(ctx)

        self.bot.fetch_user.assert_awaited_once_with(777)
        self.assertIn('No hay participantes', self.sent_text(ctx))
        self.assertNotIn('embed', ctx.send.call_args.kwargs)

    async def test_top_no_corona_a_un_exmiembro_si_el_titulo_esta_vacante(self):
        self.record_fight('a', 'guild:99', 'user:777', 'user:42', winner_name='Exmiembro')
        ctx = await self.run_top(self.guild(), fake_member(42, 'Ernesto'))
        self.assertEqual(ctx.send.call_args.kwargs['embed'].description, '🔴 Exmiembro: 1 victoria')
        self.assertEqual(self.champions.updates, [])

    async def test_primer_ganador_humano_sin_historial_se_corona(self):
        ernesto = fake_member(42, 'Ernesto')
        martina = fake_member(123, 'Martina')
        guild = self.guild(members=[ernesto, martina])

        ctx, posters = await self.fight_with_posters(mentions=[martina],
                                                     guild=guild, author=ernesto)

        self.assertEqual(self.champions.documents[99]['user_id'], 42)
        self.assertIn('crowned_at', self.champions.documents[99])
        self.assertIsNone(self.champions.documents[99]['streak'])
        filter, update, upsert = self.champions.updates[0]
        self.assertEqual(filter, {'_id': 99})
        self.assertEqual(update['$set']['user_id'], 42)
        self.assertIn('crowned_at', update['$set'])
        self.assertTrue(upsert)
        role = guild.champion_role()
        self.assertEqual(role.name, CHAMPION_ROLE_NAME)
        self.assertEqual([name for name, _ in guild.created_roles], [CHAMPION_ROLE_NAME])
        self.assert_given_role(ernesto, role)
        martina.remove_roles.assert_not_awaited()

    async def test_inicializa_el_titulo_al_cerrar_excluyendo_la_pelea_recien_insertada(self):
        # Historial previo: Ernesto 2 victorias, Martina 1.
        for i in range(2):
            self.record_fight(f'e{i}', 'guild:99', 'user:42', f'user:{700 + i}',
                              winner_name='Ernesto')
        self.record_fight('m0', 'guild:99', 'user:123', 'user:702',
                          winner_name='Martina')
        ernesto = fake_member(42, 'Ernesto')
        martina = fake_member(123, 'Martina')
        guild = self.guild(members=[ernesto, martina])
        # Ernesto desafía y pierde: sin la pelea nueva, él lidera 2–1 y queda
        # de campeón; Martina no destrona porque no fue quien desafió.
        martina_wins = [Turn(1, (0, 40), 40, '{a} golpea a {d}')]
        ctx, posters = await self.fight_with_posters(mentions=[martina],
                                                     turns=martina_wins, guild=guild,
                                                     author=ernesto, message_id=505)
        self.assertEqual(self.champions.documents[99]['user_id'], 42)
        self.assert_given_role(ernesto, guild.champion_role())
        # La consulta del campeonato excluye por _id la pelea recién insertada.
        matches = [stage['$match'] for pipeline in self.history.aggregations
                   for stage in pipeline if '$match' in stage]
        self.assertIn({'scope': 'guild:99', '_id': {'$ne': 505}, 'consented': {'$ne': True}}, matches)

    async def test_retador_que_inicia_y_vence_al_campeon_lo_destrona(self):
        ernesto = fake_member(42, 'Ernesto')
        martina = fake_member(123, 'Martina')
        guild = self.guild(members=[ernesto, martina])
        self.champions.documents[99] = {'user_id': 123}
        role = FakeRole(CHAMPION_ROLE_NAME)
        guild.roles.append(role)
        role.members.append(martina)
        # La campeona tiene más victorias históricas: aun así, el retador
        # necesita dos desafíos ganados para destronar.
        for i in range(3):
            self.record_fight(f'm{i}', 'guild:99', 'user:123', f'user:{900 + i}',
                              winner_name='Martina')

        # Primera victoria: abre la racha sin destronar.
        ctx, posters = await self.fight_with_posters(mentions=[martina],
                                                     guild=guild, author=ernesto)
        self.assertEqual(self.champions.documents[99]['user_id'], 123)
        self.assertEqual(self.champions.documents[99]['streak'],
                         {'challenger_id': 42, 'wins': 1})
        self.assertEqual(role.members, [martina])

        # Segunda victoria consecutiva del mismo retador: destrona.
        ctx, posters = await self.fight_with_posters(mentions=[martina],
                                                     guild=guild, author=ernesto,
                                                     message_id=507)
        self.assertEqual(self.champions.documents[99]['user_id'], 42)
        self.assertIsNone(self.champions.documents[99]['streak'])
        self.assert_revoked_role(martina, role)
        self.assert_given_role(ernesto, role)
        # El rol queda en manos de un solo miembro: el nuevo campeón.
        self.assertEqual(role.members, [ernesto])

    async def test_el_campeon_que_desafia_y_pierde_no_transfiere(self):
        ernesto = fake_member(42, 'Ernesto')
        martina = fake_member(123, 'Martina')
        guild = self.guild(members=[ernesto, martina])
        self.champions.documents[99] = {'user_id': 123}

        ernesto_wins = [Turn(1, (0, 40), 40, '{a} golpea a {d}')]
        ctx, posters = await self.fight_with_posters(args='<@42>', mentions=[ernesto],
                                                     turns=ernesto_wins, guild=guild,
                                                     author=martina, message_id=502)

        self.assertEqual(self.champions.documents[99], {'user_id': 123})
        self.assertEqual(self.champions.updates, [])
        ernesto.add_roles.assert_not_awaited()

    async def test_duelo_organizado_por_un_tercero_no_transfiere(self):
        ernesto = fake_member(42, 'Ernesto')
        martina = fake_member(123, 'Martina')
        leo = fake_member(456, 'Leo')
        guild = self.guild(members=[ernesto, martina, leo])
        self.champions.documents[99] = {'user_id': 123}

        leo_wins = [Turn(1, (0, 40), 40, '{a} golpea a {d}')]
        ctx, posters = await self.fight_with_posters(args='<@123> <@456>',
                                                     mentions=[martina, leo],
                                                     turns=leo_wins, guild=guild,
                                                     author=ernesto, message_id=503)

        self.assertEqual(self.champions.documents[99], {'user_id': 123})
        self.assertEqual(self.champions.updates, [])
        leo.add_roles.assert_not_awaited()

    async def test_duelo_en_privado_no_toca_el_campeonato(self):
        ctx, posters = await self.fight_with_posters(guild_id=None)

        self.assertEqual(self.champions.documents, {})
        self.assertEqual(self.champions.updates, [])

    async def test_revancha_del_retador_suma_primera_victoria_sin_destronar(self):
        ernesto = fake_member(42, 'Ernesto')
        martina = fake_member(123, 'Martina')
        guild = self.guild(members=[ernesto, martina])
        self.champions.documents[99] = {'user_id': 123}
        role = FakeRole(CHAMPION_ROLE_NAME)
        guild.roles.append(role)
        role.members.append(martina)

        # Primer duelo: Ernesto desafía a la campeona y pierde; no hay cambio.
        martina_wins = [Turn(1, (0, 40), 40, '{a} golpea a {d}')]
        ctx, posters = await self.fight_with_posters(mentions=[martina],
                                                     turns=martina_wins, guild=guild,
                                                     author=ernesto)
        self.assertEqual(self.champions.documents[99]['user_id'], 123)
        self.assertIsNone(self.champions.documents[99].get('streak'))

        # Revancha: quien pulsa (Ernesto) es el retador; su victoria cuenta
        # como primera de las dos que necesita, pero aún no destrona.
        view, button = self.rematch_button(posters[0])
        interaction = SimpleNamespace(user=ernesto, message=posters[0], response=AsyncMock(),
                                      followup=SimpleNamespace(send=AsyncMock()))
        with self.fight_patches():
            await button.callback(interaction)

        self.assertEqual(self.champions.documents[99]['user_id'], 123)
        self.assertEqual(self.champions.documents[99]['streak'],
                         {'challenger_id': 42, 'wins': 1})
        self.assertEqual(role.members, [martina])
        ernesto.add_roles.assert_not_awaited()

    async def test_revancha_de_exhibicion_no_valida_el_titulo(self):
        ernesto = fake_member(42, 'Ernesto')
        martina = fake_member(123, 'Martina')
        leo = fake_member(456, 'Leo')
        guild = self.guild(members=[ernesto, martina, leo])
        self.champions.documents[99] = {'user_id': 123}

        # Exhibición convocada por un tercero: Leo vence a la campeona, sin corona.
        leo_wins = [Turn(1, (0, 40), 40, '{a} golpea a {d}')]
        ctx, posters = await self.fight_with_posters(args='<@123> <@456>',
                                                     mentions=[martina, leo],
                                                     turns=leo_wins, guild=guild,
                                                     author=ernesto, message_id=503)
        self.assertEqual(self.champions.documents[99], {'user_id': 123})

        # La revancha pulsada por el propio Leo tampoco convierte la exhibición
        # en duelo válido para el título.
        view, button = self.rematch_button(posters[0])
        interaction = SimpleNamespace(user=leo, message=posters[0], response=AsyncMock(),
                                      followup=SimpleNamespace(send=AsyncMock()))
        with self.fight_patches(turns=leo_wins):
            await button.callback(interaction)

        self.assertEqual(self.champions.documents[99], {'user_id': 123})
        self.assertEqual(self.champions.updates, [])
        leo.add_roles.assert_not_awaited()

    async def challenge(self, guild, *, author, rival, winner=0, message_id):
        """Duelo elegible `author` vs `rival` en el guild; gana el lado `winner`."""
        turns = [Turn(winner, (40, 0) if winner == 0 else (0, 40), 40, '{a} golpea a {d}')]
        _, posters = await self.fight_with_posters(args=f'<@{rival.id}>', mentions=[rival],
                                                    turns=turns, guild=guild, author=author,
                                                    message_id=message_id)
        return self.closing_embed(posters[0]).description

    async def test_titular_sin_timestamp_no_tiene_cooldown_pero_exige_dos_victorias(self):
        ernesto = fake_member(42, 'Ernesto')
        martina = fake_member(123, 'Martina')
        guild = self.guild(members=[ernesto, martina])
        # Titular restaurado de datos antiguos: sin marca de coronación.
        self.champions.documents[99] = {'user_id': 42}

        # Primera victoria del retador: racha, sin destronar.
        text = await self.challenge(guild, author=martina, rival=ernesto, winner=0, message_id=501)
        self.assertEqual(self.champions.documents[99]['user_id'], 42)
        self.assertEqual(self.champions.documents[99]['streak'],
                         {'challenger_id': 123, 'wins': 1})
        self.assertIn('victoria 1 de 2', text)
        self.assertNotIn('nuevo campeón', text)

        # Segunda victoria consecutiva del mismo retador: destrona.
        text = await self.challenge(guild, author=martina, rival=ernesto, winner=0, message_id=502)
        self.assertEqual(self.champions.documents[99]['user_id'], 123)
        self.assertIn('nuevo campeón chileno', text)
        self.assertIsNone(self.champions.documents[99]['streak'])
        self.assertIn('crowned_at', self.champions.documents[99])

    async def test_proteccion_de_una_hora_no_acumula_racha(self):
        ernesto = fake_member(42, 'Ernesto')
        martina = fake_member(123, 'Martina')
        guild = self.guild(members=[ernesto, martina])
        with patch('cogs.deathbattle.datetime', wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)

            # Ernesto toma el título vacante: la protección nace con él.
            await self.challenge(guild, author=ernesto, rival=martina, winner=0, message_id=500)
            self.assertEqual(self.champions.documents[99]['user_id'], 42)

            # Desafío inmediato: queda exactamente una hora de protección y
            # el aviso la redondea hacia arriba sin anunciar 61 minutos.
            text = await self.challenge(guild, author=martina, rival=ernesto,
                                        winner=0, message_id=501)
            self.assertEqual(self.champions.documents[99]['user_id'], 42)
            self.assertIsNone(self.champions.documents[99].get('streak'))
            self.assertIn('protegido', text)
            self.assertIn('no cuenta para la corona', text)
            self.assertIn('60 minutos', text)
            self.assertNotIn('61 minutos', text)

            # A los 30 minutos Martina vuelve a ganar: sigue protegida.
            clock.now.return_value += timedelta(minutes=30)
            text = await self.challenge(guild, author=martina, rival=ernesto,
                                        winner=0, message_id=502)
            self.assertEqual(self.champions.documents[99]['user_id'], 42)
            self.assertIsNone(self.champions.documents[99].get('streak'))
            self.assertIn('30 minutos', text)

            # Tras la hora, la primera victoria sí abre la racha.
            clock.now.return_value += timedelta(minutes=31)
            text = await self.challenge(guild, author=martina, rival=ernesto,
                                        winner=0, message_id=503)
            self.assertEqual(self.champions.documents[99]['streak'],
                             {'challenger_id': 123, 'wins': 1})
            self.assertIn('victoria 1 de 2', text)

    async def test_derrota_del_retador_rompe_su_racha(self):
        ernesto = fake_member(42, 'Ernesto')
        martina = fake_member(123, 'Martina')
        leo = fake_member(456, 'Leo')
        guild = self.guild(members=[ernesto, martina, leo])
        self.champions.documents[99] = {'user_id': 123}

        # Victoria 1 del retador.
        await self.challenge(guild, author=ernesto, rival=martina, winner=0, message_id=501)
        self.assertEqual(self.champions.documents[99]['streak'],
                         {'challenger_id': 42, 'wins': 1})

        # Exhibición donde la campeona vence: no rompe la racha.
        turns = [Turn(1, (0, 40), 40, '{a} golpea a {d}')]
        await self.fight_with_posters(args='<@42> <@123>', mentions=[ernesto, martina],
                                      turns=turns, guild=guild, author=leo, message_id=502)
        self.assertEqual(self.champions.documents[99]['streak'],
                         {'challenger_id': 42, 'wins': 1})

        # Derrota del retador en desafío elegible: la racha se rompe.
        text = await self.challenge(guild, author=ernesto, rival=martina, winner=1, message_id=503)
        self.assertIsNone(self.champions.documents[99]['streak'])
        self.assertEqual(self.champions.documents[99]['user_id'], 123)
        self.assertIn('retiene el título', text)
        self.assertIn('pierde su racha', text)

    async def test_campeon_que_inicia_y_vence_no_rompe_la_racha_del_retador(self):
        ernesto = fake_member(42, 'Ernesto')
        martina = fake_member(123, 'Martina')
        guild = self.guild(members=[ernesto, martina])
        self.champions.documents[99] = {'user_id': 123}

        # Ernesto abre su racha de retador contra la campeona.
        await self.challenge(guild, author=ernesto, rival=martina, winner=0, message_id=501)
        self.assertEqual(self.champions.documents[99]['streak'],
                         {'challenger_id': 42, 'wins': 1})

        # La campeona inicia el duelo y gana: como no lo inició el retador,
        # la victoria no rompe la racha de Ernesto.
        text = await self.challenge(guild, author=martina, rival=ernesto, winner=0, message_id=502)
        self.assertEqual(self.champions.documents[99]['streak'],
                         {'challenger_id': 42, 'wins': 1})
        self.assertEqual(self.champions.documents[99]['user_id'], 123)
        self.assertNotIn('pierde su racha', text)

    async def test_victoria_de_otro_retador_sustituye_la_racha(self):
        ernesto = fake_member(42, 'Ernesto')
        martina = fake_member(123, 'Martina')
        leo = fake_member(456, 'Leo')
        guild = self.guild(members=[ernesto, martina, leo])
        self.champions.documents[99] = {'user_id': 123}

        await self.challenge(guild, author=ernesto, rival=martina, winner=0, message_id=501)
        # Leo también vence a la campeona: su racha sustituye a la de Ernesto.
        await self.challenge(guild, author=leo, rival=martina, winner=0, message_id=502)
        self.assertEqual(self.champions.documents[99]['streak'],
                         {'challenger_id': 456, 'wins': 1})
        # Ernesto vuelve a vencer: no hereda la racha de Leo, empieza de 1.
        text = await self.challenge(guild, author=ernesto, rival=martina, winner=0, message_id=503)
        self.assertEqual(self.champions.documents[99]['streak'],
                         {'challenger_id': 42, 'wins': 1})
        self.assertIn('victoria 1 de 2', text)
        # La segunda consecutiva del mismo retador destrona.
        await self.challenge(guild, author=ernesto, rival=martina, winner=0, message_id=504)
        self.assertEqual(self.champions.documents[99]['user_id'], 42)

    async def test_revancha_iniciada_por_el_retador_cuenta_como_segunda_victoria(self):
        ernesto = fake_member(42, 'Ernesto')
        martina = fake_member(123, 'Martina')
        guild = self.guild(members=[ernesto, martina])
        self.champions.documents[99] = {'user_id': 123}

        # Primera victoria del retador por el comando.
        ctx, posters = await self.fight_with_posters(mentions=[martina], guild=guild,
                                                     author=ernesto, message_id=501)
        self.assertEqual(self.champions.documents[99]['streak'],
                         {'challenger_id': 42, 'wins': 1})

        # Revancha pulsada por el propio retador: segunda victoria y destrona.
        _, button = self.rematch_button(posters[0])
        interaction = SimpleNamespace(user=ernesto, message=posters[0], response=AsyncMock(),
                                      followup=SimpleNamespace(send=AsyncMock()))
        with self.fight_patches():
            await button.callback(interaction)
        self.assertEqual(self.champions.documents[99]['user_id'], 42)
        self.assertIsNone(self.champions.documents[99]['streak'])

    async def test_revancha_iniciada_por_el_campeon_no_cuenta_para_el_retador(self):
        ernesto = fake_member(42, 'Ernesto')
        martina = fake_member(123, 'Martina')
        guild = self.guild(members=[ernesto, martina])
        self.champions.documents[99] = {'user_id': 123}

        ctx, posters = await self.fight_with_posters(mentions=[martina], guild=guild,
                                                     author=ernesto, message_id=501)
        self.assertEqual(self.champions.documents[99]['streak'],
                         {'challenger_id': 42, 'wins': 1})

        # La campeona pulsa la revancha y pierde: no es un desafío iniciado
        # por el retador, así que no destrona ni sustituye la racha.
        _, button = self.rematch_button(posters[0])
        interaction = SimpleNamespace(user=martina, message=posters[0], response=AsyncMock(),
                                      followup=SimpleNamespace(send=AsyncMock()))
        with self.fight_patches():
            await button.callback(interaction)
        self.assertEqual(self.champions.documents[99]['user_id'], 123)
        self.assertEqual(self.champions.documents[99]['streak'],
                         {'challenger_id': 42, 'wins': 1})

    async def test_exhibicion_del_retador_contra_el_campeon_no_cuenta(self):
        ernesto = fake_member(42, 'Ernesto')
        martina = fake_member(123, 'Martina')
        leo = fake_member(456, 'Leo')
        guild = self.guild(members=[ernesto, martina, leo])
        self.champions.documents[99] = {'user_id': 123}

        # Exhibición convocada por un tercero: Ernesto vence a la campeona,
        # pero no es un desafío elegible: no abre racha.
        await self.fight_with_posters(args='<@123> <@42>', mentions=[martina, ernesto],
                                      guild=guild, author=leo, message_id=501)
        self.assertEqual(self.champions.documents[99]['user_id'], 123)
        self.assertIsNone(self.champions.documents[99].get('streak'))

    async def test_error_de_discord_conserva_historial_y_top_recupera_el_rol(self):
        ernesto = fake_member(42, 'Ernesto')
        martina = fake_member(123, 'Martina')
        guild = self.guild(members=[ernesto, martina])
        self.champions.documents[99] = {'user_id': 42}
        role = FakeRole(CHAMPION_ROLE_NAME)
        guild.roles.append(role)
        role.members.append(ernesto)
        # Discord rechaza asignar el rol a la nueva campeona.
        martina.add_roles.side_effect = discord.HTTPException(Mock(status=403), 'sin permisos')

        # Martina acumula sus dos victorias de retadora y destrona a Ernesto:
        # el título queda registrado y el historial se conserva aunque el
        # rol no se pueda asignar.
        for message_id in (506, 507):
            ctx, posters = await self.fight_with_posters(args='<@42>', mentions=[ernesto],
                                                         guild=guild, author=martina,
                                                         message_id=message_id)
        self.assertEqual(self.champions.documents[99]['user_id'], 123)
        self.assertIn(506, self.history.documents)
        self.assertIn(507, self.history.documents)

        # `y top` recupera el rol para la campeona registrada.
        martina.add_roles.side_effect = _grant(martina)
        top_ctx = await self.run_top(guild, ernesto)
        self.assert_given_role(martina, role)
        self.assertEqual(role.members, [martina])
        lines = top_ctx.send.call_args.kwargs['embed'].description.splitlines()
        self.assertIn('👑', lines[0])
        self.assertIn('Martina', lines[0])

    async def finish_duel(self, message_id, *, winner=0, fled=False, channel=7,
                          args='<@123>', bot_rival=False):
        rival = fake_member(123, 'Martina', bot=bot_rival)
        other = fake_member(456, 'Leo')
        ctx = await self.context('y pelea ' + args, [rival, other], guild=self.guild())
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

    async def level_context(self, args='', guild_id=99, mentions=(), command='nivel'):
        guild = self.guild(guild_id) if guild_id is not None else None
        ctx = await self.context(f'y {command} {args}'.strip(), mentions, guild=guild)
        self.assertIs(ctx.command, self.bot.get_command('nivel'))
        await ctx.command.invoke(ctx)
        ctx.send.assert_awaited_once()
        return ctx

    async def level_text(self, *args, **kwargs):
        ctx = await self.level_context(*args, **kwargs)
        embed = ctx.send.await_args.kwargs['embed']
        return '\n'.join([embed.title, embed.description, *(f'{f.name}: {f.value}' for f in embed.fields)])

    async def test_nivel_premia_a_quien_recibe_el_desafio_incluso_por_huida(self):
        result = await self.finish_duel(1, winner=1, fled=True)
        self.assertIn('+100 XP', result)
        self.assertRegex(result.lower(), r'nivel 2\b')
        self.assertRegex((await self.level_text()).lower(), r'nivel 1\b')
        renamed = fake_member(123, 'Luna')
        text = await self.level_text('<@!123>', mentions=[renamed])
        self.assertIn('Luna', text)
        self.assertRegex(text.lower(), r'nivel 2\b')
        for scope in [100, None]:
            self.assertRegex((await self.level_text('<@123>', scope, [renamed])).lower(), r'nivel 1\b')

    async def test_lvl_consulta_al_ganador_sin_confundirlo_con_el_autor(self):
        await self.finish_duel(1, winner=1)
        juanito = fake_member(123, 'Juanito')
        cases = [('<@123>', juanito, 'Nivel 2 · Aspirante', '100 XP'),
                 ('', fake_member(42, 'Ernesto'), 'Nivel 1 · Aspirante', '0 XP')]
        for args, member, title, xp in cases:
            with self.subTest(args=args):
                ctx = await self.level_context(args, command='lvl', mentions=[juanito] if args else [])
                payload = ctx.send.await_args.kwargs
                self.assertFalse(payload['allowed_mentions'].users)
                embed = payload['embed']
                self.assertEqual(embed.title, title)
                self.assertEqual(embed.thumbnail.url, member.display_avatar.url)
                self.assertIn(member.display_name, embed.description)
                self.assertEqual(next(f.value for f in embed.fields if f.name == 'XP total'), xp)

    async def test_lvl_muestra_la_clase_del_usuario_en_ese_contexto(self):
        profiles = {'guild:99:user:123': {'class': 'Mecánico'}, 'dm:7:user:42': {'class': 'Otaku'}}
        self.signatures.find_one.side_effect = lambda query: profiles.get(query['_id'])
        martina = fake_member(123, 'Martina')
        self.assertIn('Clase: Mecánico', await self.level_text('<@123>', 99, [martina], command='lvl'))
        self.assertIn('Clase: Sin clase', await self.level_text(guild_id=99))
        self.assertIn('Clase: Otaku', await self.level_text(guild_id=None))
        self.signatures.update_one.assert_not_called()

    async def test_lvl_conserva_la_tarjeta_si_falla_la_lectura_de_clase(self):
        self.signatures.find_one.side_effect = PyMongoError('sin conexión')
        with self.assertLogs('cogs.deathbattle', level='ERROR'):
            text = await self.level_text()
        self.assertIn('Clase: No disponible', text)
        self.assertIn('Nivel 1 · Aspirante', text)

    async def test_lvl_solo_marca_al_titular_del_servidor_consultado(self):
        self.champions.documents[99] = {'user_id': 123}
        self.champions.documents[100] = {'user_id': 42}
        martina = fake_member(123, 'Martina')
        badge = '👑 Campeón chileno'
        text = await self.level_text('<@123>', 99, [martina], command='lvl')
        self.assertIn(badge, text)
        self.assertIn('Nivel 1 · Aspirante', text)
        self.assertNotIn(badge, await self.level_text(guild_id=99))
        self.assertIn(badge, await self.level_text(guild_id=100))
        self.assertNotIn(badge, await self.level_text('<@123>', 100, [martina]))
        self.assertNotIn(badge, await self.level_text(guild_id=101))
        self.champions.queries.clear()
        self.assertNotIn(badge, await self.level_text(guild_id=None))
        self.assertEqual(self.champions.queries, [])
        self.assertEqual(self.champions.updates, [])

    async def test_lvl_conserva_el_nivel_si_no_puede_verificar_la_insignia(self):
        self.champions.find_one = Mock(side_effect=PyMongoError('sin conexión'))
        with self.assertLogs('cogs.deathbattle', level='ERROR'):
            text = await self.level_text()
        self.assertIn('Nivel 1 · Aspirante', text)
        self.assertNotIn('👑', text)

    async def test_clase_manual_solo_id_autorizado_en_servidor(self):
        rival = fake_member(123, 'Martina')
        admin = fake_member(134686670535524352, 'Admin')

        async def run(command, author, guild):
            ctx = await self.context(f'y {command}', [rival], guild=guild, author=author)
            await ctx.command.invoke(ctx)
            return self.sent_text(ctx)

        for command in ('clase <@123> Huaso', 'clase ninguna', 'elegir 2'):
            self.assertIn('Solo el administrador', await run(command, rival, self.guild()))
        self.assertIn('Solo el administrador', await run('clase <@123> Huaso', admin, None))
        self.assertIn('Usa', await run('clase <@123> desconocida', admin, self.guild()))
        self.signatures.update_one.assert_not_called()
        self.assertIn('Martina ahora pelea como **Huaso**', await run('clase <@!123> HUASO', admin, self.guild()))
        self.signatures.update_one.assert_called_once_with(
            {'_id': 'guild:99:user:123'}, {'$set': {'class': 'Huaso'}, '$inc': {'class_revision': 1}}, upsert=True)

    async def test_clase_requiere_cv_y_canjea_solo_al_confirmar(self):
        async def open_picker(profile):
            self.signatures.find_one.return_value = profile
            ctx = await self.context('y clase', guild=self.guild())
            with patch('cogs.deathbattle.ClassPicker') as picker:
                await ctx.command.invoke(ctx)
            return ctx, picker

        ctx, picker = await open_picker({'class': 'Huaso'})
        self.assertIn('5 %', self.sent_text(ctx))
        picker.assert_not_called()
        for current in (None, 'Huaso'):
            profile = {'cv': 2}
            if current:
                profile.update({'class': current, 'class_revision': 7})
            ctx, picker = await open_picker(profile)
            owner, options, keep, redeem = picker.call_args.args
            self.assertEqual((owner, keep), (42, current))
            self.assertEqual(len(set(options)), 3)
            self.assertNotIn(current, options)
            self.signatures.update_one.assert_not_called()
            self.assertFalse(await redeem('postulante fantasma'))
            self.signatures.update_one.return_value.modified_count = 1
            choice = current or options[0]
            self.assertTrue(await redeem(choice))
            self.signatures.update_one.assert_called_once_with(
                {'_id': 'guild:99:user:42', 'cv': {'$gte': 1}, 'class_revision': profile.get('class_revision')},
                {'$inc': {'cv': -1, 'class_revision': 1}, '$set': {'class': choice}})
            self.signatures.update_one.return_value.modified_count = 0
            self.assertFalse(await redeem(choice))
            self.signatures.update_one.reset_mock()

        ctx = await self.context('y personalizar')
        with patch('cogs.deathbattle.SignatureEditor') as editor:
            await ctx.command.invoke(ctx)
        self.assertEqual(editor.call_args.args[1], [])

    def test_oferta_estable_para_el_mismo_cv(self):
        attacks = [move for moves in BATTLE_CLASSES.values() for move in moves]
        self.assertTrue(all(len(moves) == 3 for moves in BATTLE_CLASSES.values()))
        self.assertEqual(len(attacks), len(set(attacks)))
        for current in (None, *BATTLE_CLASSES):
            options = class_offer('guild:99:user:42', 3, current, user_id=42)
            self.assertEqual(options, class_offer('guild:99:user:42', 3, current, user_id=42))
            self.assertEqual(len(set(options)), 3)
            self.assertTrue(set(options) <= BATTLE_CLASSES.keys() - {current})
            self.assertNotIn('Miembro de Akatsuki', options)

    async def test_akatsuki_asignacion_y_cv_restringidos_por_id_no_por_apodo(self):
        owner = fake_member(295331863797563402, 'Itachi')
        other = fake_member(123, 'Itachi')
        admin = fake_member(134686670535524352, 'Admin')
        for member in (other, owner):
            ctx = await self.context(f'y clase <@{member.id}> Miembro de Akatsuki', [member],
                                     guild=self.guild(), author=admin)
            await ctx.command.invoke(ctx)
            if member is other:
                self.signatures.update_one.assert_not_called()
                self.assertNotIn('Miembro de Akatsuki', self.sent_text(ctx))
            else:
                self.signatures.update_one.assert_called_once_with(
                    {'_id': f'guild:99:user:{owner.id}'},
                    {'$set': {'class': 'Miembro de Akatsuki'}, '$inc': {'class_revision': 1}}, upsert=True)

        self.signatures.update_one.reset_mock()
        self.signatures.find_one.return_value = {'cv': 1, 'class': 'Ninja Akatsuki'}
        ctx = await self.context('y clase', guild=self.guild(), author=other)
        with patch('cogs.deathbattle.ClassPicker') as picker:
            await ctx.command.invoke(ctx)
        _, options, keep, redeem = picker.call_args.args
        self.assertNotIn('Miembro de Akatsuki', options)
        self.assertIsNone(keep)
        self.assertFalse(await redeem('Miembro de Akatsuki'))
        self.signatures.update_one.assert_not_called()
        self.assertTrue(any('Miembro de Akatsuki' in class_offer(f'guild:99:user:{owner.id}', rev, 'Ninja',
                                                           user_id=owner.id) for rev in range(20)))

    async def test_akatsuki_solo_el_titular_usa_tecnicas_de_itachi(self):
        owner = fake_member(295331863797563402, 'Itachi')
        self.signatures.find.return_value = [
            {'_id': f'guild:99:user:{owner.id}', 'class': 'Ninja Akatsuki', 'moves': ['Técnica personal']},
            {'_id': 'guild:99:user:123', 'class': 'Miembro de Akatsuki'}]
        with patch('deathbattle.secrets.randbelow', side_effect=lambda n: n - 1):
            ctx, _ = await self.fight_with_posters(author=owner, turns=ko_turns())
        self.assertEqual([field.name for field in ctx.send.call_args.kwargs['embed'].fields],
                         ['Itachi · Miembro de Akatsuki', 'Martina'])
        log = self.history.documents[500]['combat_log']
        self.assertEqual(log.count('Yasaka no Magatama'), 2)
        self.assertNotIn('Técnica personal', log)

    async def test_primer_golpe_garantizado_incluso_con_sorteo_alto(self):
        self.signatures.find.return_value = [{'_id': 'guild:99:user:42', 'class': 'Ninja'}]
        with patch('deathbattle.secrets.randbelow', side_effect=lambda n: n - 1):
            await self.fight_with_posters(turns=ko_turns())
        self.assertEqual(self.history.documents[500]['combat_log'].count('Ōkashō'), 1)

    async def test_buff_solo_admin_y_objetivo_aleatorio_humano(self):
        command = self.bot.get_command('buff')
        member = fake_member(42, 'Ernesto')
        ctx = await self.context('y buff', guild=self.guild(members=[member]))
        ctx.author.roles = []
        with self.assertRaises(commands.MissingRole):
            await command.can_run(ctx)
        ctx.author.roles = [SimpleNamespace(name='admin')]
        self.assertTrue(await command.can_run(ctx))
        ctx.guild.members = [member, SimpleNamespace(bot=True)]
        await command.callback(command.cog, ctx)
        self.signatures.update_one.assert_called_once_with(
            {'_id': 'guild:99:user:42'}, {'$set': {'buff': True}, '$unset': {'nerf': ''}}, upsert=True)

    async def test_nerfear_solo_admin_y_reemplaza_buff(self):
        command = self.bot.get_command('nerfear')
        member = fake_member(42, 'Ernesto')
        ctx = await self.context('y nerfear', guild=self.guild(members=[member]))
        ctx.author.roles = []
        with self.assertRaises(commands.MissingRole):
            await command.can_run(ctx)
        ctx.author.roles = [SimpleNamespace(name='admin')]
        self.assertTrue(await command.can_run(ctx))
        ctx.guild.members = [member, SimpleNamespace(bot=True)]
        await command.callback(command.cog, ctx)
        self.signatures.update_one.assert_called_once_with(
            {'_id': 'guild:99:user:42'}, {'$set': {'nerf': True}, '$unset': {'buff': ''}}, upsert=True)

    async def test_efecto_solo_se_aplica_si_se_consume(self):
        for effect, marker in [('buff', '✨'), ('nerf', '🔻')]:
            self.signatures.find.return_value = [{'_id': 'guild:99:user:123', effect: True}]
            for modified in (1, 0):
                self.signatures.update_one.return_value.modified_count = modified
                mid = 600 + modified + 2 * (effect == 'nerf')
                with patch('cogs.deathbattle.battle_with_effects', return_value=ko_turns()) as battle:
                    await self.fight_with_posters(turns=ko_turns(), message_id=mid)
                if modified:
                    battle.assert_called_once_with({1: effect})
                else:
                    battle.assert_not_called()
                self.assertEqual(marker in self.history.documents[mid]['combat_log'], bool(modified))

    async def test_top_suma_reinados_y_conserva_horas_al_perder(self):
        first, second = fake_member(42, 'Ernesto'), fake_member(123, 'Martina')
        guild = self.guild(members=[first, second])
        self.record_fight('a', 'guild:99', 'user:42', 'user:123', winner_name='Ernesto')
        self.record_fight('b', 'guild:99', 'user:123', 'user:42', winner_name='Martina')
        self.champions.documents[99] = {
            'user_id': 42, 'champion_seconds': {'42': 3600},
            'crowned_at': datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=90)}
        ctx = await self.run_top(guild, first)
        self.assertIn('2.50 h de campeón', ctx.send.call_args.kwargs['embed'].description)
        self.assertNotIn('0.00 h de campeón', ctx.send.call_args.kwargs['embed'].description)
        await self.bot.get_cog('DeathBattle').set_champion(guild, second)
        ctx = await self.run_top(guild, first)
        self.assertIn('2.50 h de campeón', ctx.send.call_args.kwargs['embed'].description)
        self.assertNotIn('0.00 h de campeón', ctx.send.call_args.kwargs['embed'].description)

    async def test_clases_en_cartelera_y_log_sin_mezclar_los_ataques(self):
        self.signatures.find.return_value = [
            {'_id': 'guild:99:user:42', 'class': 'Ninja', 'moves': ['Remolino']},
            {'_id': 'guild:99:user:123', 'class': 'Arquero'}]
        with patch('deathbattle.secrets.randbelow', return_value=0):
            ctx, posters = await self.fight_with_posters(turns=ko_turns())
        self.assertEqual([field.name for field in ctx.send.call_args.kwargs['embed'].fields],
                         ['Ernesto · Ninja', 'Martina · Arquero'])
        log = self.history.documents[500]['combat_log']
        self.assertIn('Ernesto · Ninja vs. Martina · Arquero', log)
        self.assertIn('Ernesto usa Rasenshuriken contra Martina (10 pv de daño)', log)
        self.assertIn('Martina usa Disparo Arcano contra Ernesto (10 pv de daño)', log)
        self.assertEqual(log.count('Remolino'), 1)
        self.assertIn('Rasenshuriken', self.closing_embed(posters[0]).description)
        self.assertEqual(self.history.documents[500]['winner']['name'], 'Ernesto')

    async def test_firma_desbloquea_el_segundo_nombre_al_llegar_a_50_en_ese_scope(self):
        guild = self.guild()

        async def open_editor(scope):
            ctx = await self.context('y personalizar', guild=scope)
            self.assertEqual(ctx.command.name, 'personalizar')
            self.assertIs(ctx.command, self.bot.get_command('firma'))
            with patch('cogs.deathbattle.SignatureEditor') as editor:
                await ctx.command.invoke(ctx)
            return editor.call_args.args

        wins = 0
        while progress((wins + 1) * WIN_XP).level < 50:
            self.record_fight(wins, 'guild:99', 'user:42', f'user:{wins + 1000}')
            self.history.documents[wins]['xp_day'] = '2026-01-01'
            wins += 1
        self.assertEqual(progress(wins * WIN_XP).level, 49)
        owner, names, slots, _ = await open_editor(guild)
        self.assertEqual((owner, names, slots), (42, [], 1))
        self.assertIn('segundo movimiento', await self.finish_duel(10000))
        self.signatures.find_one.return_value = {'moves': ['Golpe lunar']}
        owner, names, slots, save = await open_editor(guild)
        self.assertEqual((owner, names, slots), (42, ['Golpe lunar'], 2))
        await save(['Golpe lunar', 'Aurora'])
        self.signatures.update_one.assert_called_once_with(
            {'_id': 'guild:99:user:42'}, {'$set': {'moves': ['Golpe lunar', 'Aurora']}}, upsert=True)
        self.assertEqual((await open_editor(None))[2], 1)
        self.signatures.find_one.assert_called_with({'_id': 'dm:7:user:42'})

    async def test_firma_respeta_esquiva_dueno_y_dano(self):
        self.signatures.find.return_value = [
            {'_id': 'guild:99:user:42', 'moves': ['Uno', 'Rayo {a} ** @everyone']},
            {'_id': 'guild:99:user:123', 'moves': ['Aurora']}]
        turns = [Turn(0, (100, 100), 0, '{d} esquiva'),
                 Turn(1, (80, 100), 20, '{a} golpea a {d}'),
                 Turn(0, (80, 70), 30, '¡Contraataque! {a} golpea a {d}'),
                 Turn(1, (0, 70), 80, '{a} remata a {d}')]
        with patch('cogs.deathbattle.secrets.choice', side_effect=lambda moves: moves[-1]):
            _, posters = await self.fight_with_posters(turns=turns)
        descriptions = [c.kwargs['embed'].description for c in posters[0].edit.await_args_list]
        self.assertNotIn('usa', descriptions[0])
        self.assertIn('Martina usa **Aurora**', descriptions[1])
        self.assertIn(r'Ernesto usa **Rayo {a} \*\*', descriptions[2])
        self.assertNotIn('@everyone', descriptions[2])
        self.assertIn('¡Contraataque!', descriptions[2])
        self.assertIn('30 pv de daño', descriptions[2])
        self.assertNotIn('Aurora', descriptions[-1])
        self.signatures.find.assert_called_once_with({'_id': {'$in': ['guild:99:user:42', 'guild:99:user:123']}})

    def cv_increments(self):
        """Llamadas de $inc de cv registradas sobre la colección de firmas."""
        return [call for call in self.signatures.update_one.call_args_list
                if call.args[1:2] == ({'$inc': {'cv': 1}},)]

    async def finish_dm_duel(self, message_id, *, winner=0):
        """Duelo por DM contra un humano, con la tirada de cv activada."""
        member = fake_member(123, 'Martina')
        ctx = await self.context('y pelea <@123>', [member])
        ctx.message.id = message_id
        hp = (40, 0) if winner == 0 else (0, 40)
        turn = Turn(winner, hp, 12, '{a} golpea a {d}')
        with patch('cogs.deathbattle.simulate_battle', return_value=[turn]), \
             patch('cogs.deathbattle.read_avatar', new=AsyncMock(return_value=None)), \
             patch('cogs.deathbattle.render_battle_card',
                   side_effect=lambda *a, **kw: BytesIO(b'card')), \
             patch('cogs.deathbattle.asyncio.sleep', new_callable=AsyncMock):
            await ctx.command.invoke(ctx)
        return str(ctx.send.return_value.edit.await_args.kwargs['embed'].to_dict())

    async def test_cv_drop_frontera_de_la_tirada_4_y_5(self):
        with patch.object(DeathBattle, 'cv_drop_roll', REAL_CV_DROP_ROLL), \
             patch('cogs.deathbattle.secrets.randbelow', return_value=4):
            self.assertTrue(DeathBattle.cv_drop_roll(None))
            self.assertTrue(DeathBattle.cv_drop_roll(None))  # Determinista dentro del parche.
        with patch.object(DeathBattle, 'cv_drop_roll', REAL_CV_DROP_ROLL), \
             patch('cogs.deathbattle.secrets.randbelow', return_value=5):
            self.assertFalse(DeathBattle.cv_drop_roll(None))

    async def test_cv_drop_premia_y_anuncia_al_ganador_humano(self):
        for winner, key, name in [(0, 'guild:99:user:42', 'Ernesto'),
                                  (1, 'guild:99:user:123', 'Martina')]:
            with self.subTest(winner=winner):
                self.signatures.reset_mock()
                self.signatures.find.return_value = []
                self.signatures.find_one.return_value = None
                with patch('cogs.deathbattle.DeathBattle.cv_drop_roll', return_value=True):
                    result = await self.finish_duel(10 + winner, winner=winner)
                self.assertIn(f'📄 Currículum Vitae añadido al inventario de {name}. '
                              f'Úsalo con `y clase`.', result)
                self.signatures.update_one.assert_called_once_with(
                    {'_id': key}, {'$inc': {'cv': 1}}, upsert=True)

    async def test_cv_drop_cuenta_pve_y_exhibicion_pero_nunca_bots_ni_personajes(self):
        with patch('cogs.deathbattle.DeathBattle.cv_drop_roll', return_value=True):
            # PVE: el humano vence a un bot (sin XP, pero con CV).
            self.assertIn('📄 Currículum Vitae añadido al inventario de Ernesto. '
                          'Úsalo con `y clase`.',
                          await self.finish_duel(1, bot_rival=True))
            # Exhibición organizada por un tercero: gana un participante humano.
            self.assertIn('📄 Currículum Vitae añadido al inventario de Martina. '
                          'Úsalo con `y clase`.',
                          await self.finish_duel(2, args='<@123> <@456>'))
        self.assertEqual([call.args[0]['_id'] for call in self.cv_increments()],
                         ['guild:99:user:42', 'guild:99:user:123'])
        # Un bot que gana no sortea ni acumula CV.
        self.signatures.reset_mock()
        with patch('cogs.deathbattle.DeathBattle.cv_drop_roll',
                   return_value=True) as roll:
            result = await self.finish_duel(3, winner=1, bot_rival=True)
        roll.assert_not_called()
        self.assertNotIn('Currículum Vitae', result)
        self.signatures.update_one.assert_not_called()
        # Un personaje (sin miembro de Discord) que gana, tampoco.
        with patch('cogs.deathbattle.DeathBattle.cv_drop_roll',
                   return_value=True) as roll:
            result = await self.finish_duel(4, winner=1, args='<@123> <Dragón>')
        roll.assert_not_called()
        self.assertNotIn('Currículum Vitae', result)
        self.signatures.update_one.assert_not_called()

    async def test_cv_drop_tambien_en_huida_y_en_dm(self):
        with patch('cogs.deathbattle.DeathBattle.cv_drop_roll', return_value=True):
            self.assertIn('📄 Currículum Vitae añadido al inventario de Ernesto. '
                          'Úsalo con `y clase`.',
                          await self.finish_duel(1, fled=True))
            self.assertIn('📄 Currículum Vitae añadido al inventario de Ernesto. '
                          'Úsalo con `y clase`.',
                          await self.finish_dm_duel(2))
        self.assertEqual([call.args[0]['_id'] for call in self.cv_increments()],
                         ['guild:99:user:42', 'dm:7:user:42'])

    async def test_cv_drop_no_duplica_en_reintentos_ni_premia_sin_tirada(self):
        with patch('cogs.deathbattle.DeathBattle.cv_drop_roll', return_value=True):
            self.assertIn('📄 Currículum Vitae añadido al inventario de Ernesto. '
                          'Úsalo con `y clase`.',
                          await self.finish_duel(4))
            # Reintento con el mismo id de mensaje: la pelea ya estaba registrada.
            self.assertNotIn('Currículum Vitae', await self.finish_duel(4))
        self.assertEqual(len(self.cv_increments()), 1)
        # Tirada fallida: ni anuncio ni escritura.
        self.signatures.reset_mock()
        with patch('cogs.deathbattle.DeathBattle.cv_drop_roll', return_value=False):
            result = await self.finish_duel(5)
        self.assertNotIn('Currículum Vitae', result)
        self.signatures.update_one.assert_not_called()

    async def test_cv_drop_error_de_escritura_no_rompe_otros_premios(self):
        self.signatures.update_one.side_effect = PyMongoError('sin conexión')
        with patch('cogs.deathbattle.DeathBattle.cv_drop_roll', return_value=True):
            with self.assertLogs('cogs.deathbattle', level='ERROR'):
                result = await self.finish_duel(1)
        self.assertIn('+100 XP', result)
        self.assertIn('Historial cara a cara', result)
        self.assertNotIn('Currículum Vitae', result)

    async def test_fallo_de_lectura_de_firmas_no_impide_la_pelea(self):
        self.signatures.find.side_effect = PyMongoError('sin conexión')
        with self.assertLogs('cogs.deathbattle', level='ERROR'):
            result = await self.finish_duel(1)
        self.assertIn('+100 XP', result)
        self.assertIn(1, self.history.documents)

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
                                             (3, '<@123> <Dragón>', False)]:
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
        self.assertIn('Nivel máximo', text)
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
        self.assertIn('█', text)
        self.assertIn('░', text)

    async def test_nivel_rechaza_personajes_y_bots_sin_consultar_historial(self):
        bot = SimpleNamespace(id=123, display_name='Ybot', bot=True)
        for args, mentions in [('Dragón', []), ('<@123>', [bot]), ('<@456>', []), ('a b', [])]:
            text = self.sent_text(await self.level_context(args, mentions=mentions, command='lvl'))
            self.assertTrue(text)
            self.assertNotIn('Aspirante', text)
        self.assertEqual(self.history.aggregations, [])

    async def test_no_anuncia_premio_si_no_puede_leer_la_xp(self):
        self.history.aggregate = Mock(side_effect=PyMongoError('sin conexión'))
        with self.assertLogs('cogs.deathbattle', level='ERROR'):
            result = await self.finish_duel(1)
            text = self.sent_text(await self.level_context())
        self.assertNotIn('+100 XP', result)
        self.assertNotIn('Aspirante', text)
        self.assertIn('xp_day', self.history.documents[1])

    async def test_victorias_en_canales_distintos_comparten_cupo_y_bloqueo(self):
        rival = fake_member(123, 'Martina')
        contexts = [await self.context('y pelea <@123>', [rival], guild=self.guild())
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
            denied = [ctx for ctx in contexts if not ctx.send.return_value.edit.await_args]
            self.assertEqual(len(denied), 3)
            for ctx in denied:
                self.assertIn('ya está peleando', self.sent_text(ctx))
                await ctx.command.callback(ctx.command.cog, ctx, p1='<@123>')
        outcomes = [str(ctx.send.return_value.edit.await_args.kwargs['embed'].to_dict())
                    for ctx in contexts]
        self.assertEqual(sum('+100 XP' in text for text in outcomes), 3)
        self.assertEqual(sum('UTC' in text for text in outcomes), 1)
        self.assertEqual(len(self.history.documents), 4)

    async def fight_with_posters(self, *, args='<@123>', mentions=None, turns=None,
                                 message_id=500, guild_id=99, guild=None, author=None):
        """Corre una pelea capturando las carteleras que se envían al canal."""
        rival = fake_member(123, 'Martina')
        mentions = [rival] if mentions is None else mentions
        if guild is None:
            guild = self.guild(guild_id) if guild_id is not None else None
        ctx = await self.context('y pelea ' + args, mentions, guild=guild, author=author)
        ctx.message.id = message_id
        ctx.author.bot = False
        posters = []

        async def send(*sent, **kwargs):
            poster = SimpleNamespace(id=1000 + len(posters), channel=ctx.channel,
                                     edit=AsyncMock(), add_reaction=AsyncMock())
            posters.append(poster)
            return poster

        ctx.send = AsyncMock(side_effect=send)
        with self.fight_patches(turns):
            await ctx.command.invoke(ctx)
        return ctx, posters

    def fight_patches(self, turns=None):
        """Parches del motor para correr peleas (y revanchas) en las pruebas."""
        if turns is None:
            turns = [Turn(0, (40, 0), 40, '{a} golpea a {d}')]
        stack = ExitStack()
        stack.enter_context(patch('cogs.deathbattle.simulate_battle', return_value=turns))
        stack.enter_context(patch('cogs.deathbattle.read_avatar', new=AsyncMock(return_value=None)))
        stack.enter_context(patch('cogs.deathbattle.render_battle_card',
                                  side_effect=lambda *a, **kw: BytesIO(b'card')))
        stack.enter_context(patch('cogs.deathbattle.asyncio.sleep', new_callable=AsyncMock))
        return stack

    def closing_embed(self, poster):
        return poster.edit.await_args.kwargs['embed']

    def rematch_button(self, poster):
        view = next(call.kwargs['view'] for call in poster.edit.await_args_list
                    if call.kwargs.get('view') is not None)
        return view, next(button for button in view.children if button.label == 'Revancha')

    def closing_view(self, poster):
        """Última edición de la cartelera que lleva view (el cierre o el
        reajuste tras revancha/timeout)."""
        return next(call.kwargs['view'] for call in reversed(poster.edit.await_args_list)
                    if call.kwargs.get('view') is not None)

    def log_button(self, poster):
        """Botón convencional 'Ver log de combate' del cierre de la cartelera."""
        view = self.closing_view(poster)
        button = next(button for button in view.children
                      if button.label == 'Ver log de combate')
        self.assertIsInstance(button, discord.ui.Button)
        return view, button

    def persistent_log_views(self):
        """Vistas registradas en el bot que ofrecen el log de combate."""
        return [view for view in self.bot.persistent_views
                if any(getattr(child, 'label', None) == 'Ver log de combate'
                       for child in view.children)]

    def spectator_interaction(self, poster, user_id=999):
        spectator = fake_member(user_id, 'Espectador')
        return SimpleNamespace(client=self.bot, user=spectator, message=poster,
                               response=SimpleNamespace(send_message=AsyncMock(),
                                                        defer=AsyncMock()),
                               followup=SimpleNamespace(send=AsyncMock()))

    def martina_of(self, ctx):
        return next(member for member in ctx.message.mentions if member.id == 123)

    async def test_cierre_muestra_marcador_historico_desde_la_primera_pelea(self):
        ctx, posters = await self.fight_with_posters()

        closing = self.closing_embed(posters[0])
        self.assertIn('Historial cara a cara: Ernesto 1 – 0 Martina', closing.description)

    async def test_marcador_cuenta_peleas_invertidas_y_tambien_en_exhibiciones(self):
        self.record_fight('a', 'guild:99', 'user:123', 'user:42',
                          winner_name='Martina', loser_name='Ernesto')
        self.record_fight('b', 'guild:99', 'user:123', 'user:42')
        self.record_fight('c', 'guild:99', 'user:42', 'user:123')

        ctx, posters = await self.fight_with_posters()
        self.assertIn('Historial cara a cara: Ernesto 2 – 2 Martina',
                      self.closing_embed(posters[0]).description)

        fled = [Turn(1, (10, 32), 12, '{a} golpea a {d}', defender_fled=True)]
        ctx, posters = await self.fight_with_posters(args='<Luna> <Sol>', mentions=[],
                                                     turns=fled, message_id=501)
        self.assertIn('Historial cara a cara: Luna 0 – 1 Sol',
                      self.closing_embed(posters[0]).description)

    async def test_fallo_de_guardado_no_muestra_marcador(self):
        self.history.update_one = Mock(side_effect=PyMongoError('sin conexión'))
        with self.assertLogs('cogs.deathbattle', level='ERROR'):
            ctx, posters = await self.fight_with_posters()

        self.assertEqual(self.history.documents, {})
        self.assertTrue(any('no pude confirmar' in str(call.args)
                            for call in ctx.send.call_args_list if call.args))
        self.assertNotIn('Historial', self.closing_embed(posters[0]).description)

    async def test_fallo_de_estadisticas_no_inventa_marcador(self):
        self.history.count_documents = Mock(side_effect=PyMongoError('sin conexión'))
        with self.assertLogs('cogs.deathbattle', level='ERROR'):
            ctx, posters = await self.fight_with_posters()

        self.assertIn(500, self.history.documents)
        closing = self.closing_embed(posters[0])
        self.assertNotIn('Historial', closing.description)
        self.assertIn('+100 XP', closing.description)

    async def test_logros_y_titulo_por_servidor(self):
        guild = self.guild()
        ctx = await self.context('y titulo equipar Primera sangre', guild=guild)
        await ctx.command.invoke(ctx)
        self.signatures.update_one.assert_not_called()
        self.assertIn('🔒', self.sent_text(ctx))
        self.record_fight(1, 'guild:99', 'user:42', 'user:123')
        self.record_fight(2, 'guild:98', 'user:42', 'user:123')
        self.history.documents[2]['winner_hp'] = 1
        ctx = await self.context('y logros <@42>', [fake_member(42, 'Ernesto')], guild=guild)
        await ctx.command.invoke(ctx)
        listing = ctx.send.await_args.kwargs['embed'].description
        self.assertIn('🏅 **Primera sangre**', listing)
        self.assertIn('🔒 **Inmortal de milagro**', listing)
        ctx = await self.context('y titulo equipar primera sangre', guild=guild)
        await ctx.command.invoke(ctx)
        self.signatures.update_one.assert_called_once_with(
            {'_id': 'guild:99:user:42'}, {'$set': {'battle_title': 'Primera sangre'}}, upsert=True)
        self.signatures.find.return_value = [{'_id': 'guild:99:user:42', 'battle_title': 'Primera sangre'}]
        _, posters = await self.fight_with_posters()
        self.assertIn('🏅 Primera sangre', self.closing_embed(posters[0]).fields[0].name)
        ctx = await self.context('y titulo quitar', guild=guild)
        await ctx.command.invoke(ctx)
        self.assertIsNone(self.signatures.update_one.call_args.args[1]['$set']['battle_title'])

    async def test_racha_y_maldicion_ignoran_otros_rivales(self):
        from deathbattle_honors import unlocked
        for i in range(5):
            self.record_fight(i, 'guild:99', 'user:123', 'user:42')
        self.record_fight(6, 'guild:99', 'user:42', 'user:88')
        _, posters = await self.fight_with_posters()
        self.assertIn('rompe una racha de 5 derrotas', self.closing_embed(posters[0]).description)
        self.assertIn('Paternidad', unlocked(self.history, 'guild:99', 'user:123'))
        self.assertIn('Se acabó la maldición', unlocked(self.history, 'guild:99', 'user:42'))

    async def test_venganza_y_ultimo_pv(self):
        from deathbattle_honors import unlocked
        ctx, posters = await self.fight_with_posters()
        _, button = self.rematch_button(posters[0])
        interaction = SimpleNamespace(user=ctx.author, message=posters[0], response=AsyncMock())
        with self.fight_patches([Turn(1, (0, 1), 30, '{a} golpea a {d}')]):
            await button.callback(interaction)
        self.assertIn('Venganza de Martina', self.closing_embed(posters[1]).description)
        self.assertEqual(unlocked(self.history, 'guild:99', 'user:123'),
                         {'Primera sangre', 'Inmortal de milagro', 'Venganza'})

    async def test_registra_final_y_turnos_de_nuevas_peleas(self):
        ctx, posters = await self.fight_with_posters()
        self.assertEqual(self.history.documents[500]['final'], 'ko')
        self.assertEqual(self.history.documents[500]['turns'], 1)

        fled = [Turn(1, (10, 32), 12, '{a} golpea a {d}', defender_fled=True)]
        ctx, posters = await self.fight_with_posters(turns=fled, message_id=501)
        self.assertEqual(self.history.documents[501]['final'], 'huida')
        self.assertEqual(self.history.documents[501]['turns'], 1)

    async def test_boton_revancha_solo_con_participantes_humanos(self):
        # Dos personajes sin cuentas: cierre sin Revancha, pero con log.
        ctx, posters = await self.fight_with_posters(args='<Luna> <Sol>', mentions=[])
        view, log = self.log_button(posters[0])
        self.assertEqual([b.label for b in view.children], ['Ver log de combate'])

        # Una cuenta humana involucrada: Revancha y log en el cierre.
        ctx, posters = await self.fight_with_posters(args='<@123> <Dragón>', message_id=501)
        view, button = self.rematch_button(posters[0])
        self.assertEqual(button.label, 'Revancha')
        self.assertEqual(view.humans, {123})
        self.assertIn('Ver log de combate', [b.label for b in view.children])

    async def test_revancha_restringida_unica_y_conserva_rivales_orden_y_xp(self):
        ctx, posters = await self.fight_with_posters()
        view, button = self.rematch_button(posters[0])
        martina = self.martina_of(ctx)

        # Quien no participó no puede pedir la revancha: la restricción vive
        # en el callback, no en interaction_check de la vista.
        outsider = SimpleNamespace(user=SimpleNamespace(id=999), message=posters[0],
                                   response=AsyncMock())
        await button.callback(outsider)
        outsider.response.send_message.assert_awaited_once()
        self.assertIn('participantes', outsider.response.send_message.await_args.args[0])
        self.assertFalse(view.used)
        self.assertEqual(len(posters), 1)

        # Un participante humano la pide: se abre una sola cartelera nueva.
        interaction = SimpleNamespace(user=martina, message=posters[0], response=AsyncMock(),
                                     followup=SimpleNamespace(send=AsyncMock()))
        with self.fight_patches():
            await button.callback(interaction)
        interaction.response.defer.assert_awaited_once()
        self.assertEqual(len(posters), 2)
        self.assertNotEqual(posters[1].id, posters[0].id)

        # Mismos rivales en el mismo orden, sin menciones ni comandos como texto.
        rematch_start = ctx.send.call_args_list[1].kwargs
        self.assertEqual([f.name for f in rematch_start['embed'].fields], ['Ernesto', 'Martina'])
        self.assertIs(rematch_start['allowed_mentions'].everyone, False)
        for call in ctx.send.call_args_list:
            self.assertFalse(call.args)

        # Registro con id único de la revancha y reglas de XP originales.
        self.assertIn(500, self.history.documents)
        self.assertIn(posters[1].id, self.history.documents)
        rematch_doc = self.history.documents[posters[1].id]
        self.assertEqual(rematch_doc['scope'], 'guild:99')
        self.assertEqual({rematch_doc['winner']['key'], rematch_doc['loser']['key']},
                         {'user:42', 'user:123'})
        closing = self.closing_embed(posters[1])
        self.assertIn('+100 XP', closing.description)
        self.assertIn('Historial cara a cara: Ernesto 2 – 0 Martina', closing.description)
        # El cierre de la revancha ofrece el log, pero no otra Revancha.
        rematch_view = self.closing_view(posters[1])
        self.assertIn('Ver log de combate', [b.label for b in rematch_view.children])
        self.assertNotIn('Revancha', [b.label for b in rematch_view.children])

        # Una sola revancha por cartelera: el segundo clic se rechaza.
        second = SimpleNamespace(user=martina, message=posters[0], response=AsyncMock())
        await button.callback(second)
        second.response.send_message.assert_awaited_once()
        self.assertIn('revancha', second.response.send_message.await_args.args[0])
        self.assertEqual(len(posters), 2)

        # La cartelera original conserva el log sin la Revancha.
        self.assertEqual([b.label for b in self.closing_view(posters[0]).children],
                         ['Ver log de combate'])

    async def test_revancha_de_exhibicion_no_otorga_xp(self):
        ctx, posters = await self.fight_with_posters(args='<@123> <Dragón>')
        view, button = self.rematch_button(posters[0])
        martina = self.martina_of(ctx)

        interaction = SimpleNamespace(user=martina, message=posters[0], response=AsyncMock(),
                                     followup=SimpleNamespace(send=AsyncMock()))
        with self.fight_patches():
            await button.callback(interaction)
        self.assertEqual(len(posters), 2)

        rematch_doc = self.history.documents[posters[1].id]
        self.assertNotIn('xp_day', rematch_doc)
        closing = self.closing_embed(posters[1])
        self.assertNotIn('+100 XP', closing.description)
        self.assertIn('Historial cara a cara: Martina 2 – 0 Dragón', closing.description)
        # El cierre de la revancha ofrece el log, pero no otra Revancha.
        rematch_view = self.closing_view(posters[1])
        self.assertIn('Ver log de combate', [b.label for b in rematch_view.children])
        self.assertNotIn('Revancha', [b.label for b in rematch_view.children])

    async def test_revancha_comparte_bloqueo_por_canal_con_el_comando(self):
        ctx, posters = await self.fight_with_posters()
        view, button = self.rematch_button(posters[0])
        martina = self.martina_of(ctx)
        max_concurrency = ctx.command._max_concurrency

        # Canal ocupado por el comando: la revancha se rechaza sin arrancar.
        await max_concurrency.acquire(ctx)
        busy = SimpleNamespace(user=martina, message=posters[0], response=AsyncMock())
        await button.callback(busy)
        busy.response.send_message.assert_awaited_once()
        self.assertIn('Ya hay un combate', busy.response.send_message.await_args.args[0])
        self.assertEqual(len(posters), 1)
        self.assertFalse(view.used)
        await max_concurrency.release(ctx)

        # Revancha en curso: el comando queda bloqueado en el mismo canal.
        started, resume = asyncio.Event(), asyncio.Event()

        async def send(*sent, **kwargs):
            poster = SimpleNamespace(id=1000 + len(posters), channel=ctx.channel,
                                     edit=AsyncMock(), add_reaction=AsyncMock())
            posters.append(poster)
            if len(posters) == 2:
                async def block(**kw):
                    started.set()
                    await resume.wait()
                poster.edit = AsyncMock(side_effect=block)
            return poster

        ctx.send = AsyncMock(side_effect=send)
        interaction = SimpleNamespace(user=martina, message=posters[0], response=AsyncMock(),
                                      followup=SimpleNamespace(send=AsyncMock()))
        with self.fight_patches():
            rematch = asyncio.create_task(button.callback(interaction))
            try:
                await asyncio.wait_for(started.wait(), timeout=3)
                other = await self.context('y pelea <C> <D>', guild=self.guild())
                other.channel.id = ctx.channel.id
                with self.assertRaises(commands.MaxConcurrencyReached):
                    await other.command.invoke(other)
            finally:
                resume.set()
            await rematch
        self.assertIn(posters[1].id, self.history.documents)

    async def test_segundo_clic_con_la_revancha_en_curso_no_abre_otra_cartelera(self):
        ctx, posters = await self.fight_with_posters()
        view, button = self.rematch_button(posters[0])
        martina = self.martina_of(ctx)

        started, resume = asyncio.Event(), asyncio.Event()

        async def send(*sent, **kwargs):
            poster = SimpleNamespace(id=1000 + len(posters), channel=ctx.channel,
                                      edit=AsyncMock(), add_reaction=AsyncMock())
            posters.append(poster)
            if len(posters) == 2:
                async def block(**kw):
                    started.set()
                    await resume.wait()
                poster.edit = AsyncMock(side_effect=block)
            return poster

        ctx.send = AsyncMock(side_effect=send)
        first = SimpleNamespace(user=martina, message=posters[0], response=AsyncMock(),
                                followup=SimpleNamespace(send=AsyncMock()))
        # El autor del comando también es participante humano y puede pulsar.
        second = SimpleNamespace(user=ctx.author, message=posters[0], response=AsyncMock())
        with self.fight_patches():
            rematch = asyncio.create_task(button.callback(first))
            try:
                await asyncio.wait_for(started.wait(), timeout=3)
                await button.callback(second)
            finally:
                resume.set()
            await rematch
        # El segundo clic se rechaza y no abre otra cartelera.
        second.response.send_message.assert_awaited_once()
        self.assertIn('revancha', second.response.send_message.await_args.args[0])
        self.assertEqual(len(posters), 2)
        self.assertIn(posters[1].id, self.history.documents)

    async def test_clic_tardio_retira_la_revancha_y_conserva_el_log(self):
        ctx, posters = await self.fight_with_posters()
        view, button = self.rematch_button(posters[0])

        await view.on_timeout()
        # El log persiste en la cartelera; sólo se retira la Revancha.
        self.assertEqual([b.label for b in self.closing_view(posters[0]).children],
                         ['Ver log de combate'])

    async def test_log_de_combate_registra_turnos_narracion_pv_y_resultado(self):
        ctx, posters = await self.fight_with_posters(turns=ko_turns())
        document = self.history.documents[500]
        # El log se consulta por el id de la cartelera, no del comando.
        self.assertEqual(document['poster_id'], posters[0].id)
        log = document['combat_log']
        self.assertIsInstance(log, str)
        for number in (1, 2, 3):
            self.assertIn(f'Turno {number}', log)
        # Los turnos aparecen en orden y el resultado cierra el log.
        self.assertLess(log.index('Turno 1'), log.index('Turno 2'))
        self.assertLess(log.index('Turno 2'), log.index('Turno 3'))
        self.assertLess(log.index('Turno 3'), log.index('KO'))
        # Narración de cada turno y PV tras el golpe.
        self.assertIn('golpea a', log)
        self.assertIn('responde a', log)
        self.assertIn('remata a', log)
        self.assertIn('PV iniciales: 100 – 100', log)
        self.assertIn('PV: 100 – 90', log)
        self.assertIn('PV: 90 – 0', log)
        self.assertIn('Ernesto', log)

    async def test_logs_de_combate_distintos_por_pelea_y_por_final(self):
        ctx, posters = await self.fight_with_posters()
        ko_log = self.history.documents[500]['combat_log']
        # Cada cartelera apunta a su propio documento.
        self.assertEqual(self.history.documents[500]['poster_id'], posters[0].id)

        fled = [Turn(1, (10, 32), 12, '{a} golpea a {d}', defender_fled=True)]
        ctx, posters = await self.fight_with_posters(turns=fled, message_id=501)
        huida_log = self.history.documents[501]['combat_log']
        self.assertEqual(self.history.documents[501]['poster_id'], posters[0].id)

        self.assertNotEqual(ko_log, huida_log)
        self.assertIn('KO', ko_log)
        self.assertIn('huida', huida_log.lower())
        self.assertIn('Turno 1', huida_log)
        self.assertIn('PV: 10 – 32', huida_log)

    async def test_espectador_ve_el_log_por_poster_id(self):
        ctx, posters = await self.fight_with_posters()
        # La vista persistente del bot recupera el log desde el historial:
        # es el camino que sigue cualquier espectador tras expirar la vista.
        view, = self.persistent_log_views()
        self.assertIsNone(view.combat_log)
        button = next(child for child in view.children
                      if child.label == 'Ver log de combate')
        interaction = self.spectator_interaction(posters[0])

        await button.callback(interaction)

        # Consulta por poster_id con proyección del log.
        self.assertIn(({'poster_id': posters[0].id}, {'combat_log': 1}),
                      self.history.queries)
        interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        interaction.response.send_message.assert_not_awaited()
        call = interaction.followup.send.await_args
        self.assertIn('Turno 1', call.args[0])
        self.assertIn('KO', call.args[0])
        self.assertIs(call.kwargs.get('ephemeral'), True)
        self.assertIn('allowed_mentions', call.kwargs)

    async def test_log_largo_se_envia_como_adjunto_txt(self):
        narration = '{a} golpea a {d} ' + 'zorro ' * 400
        turns = [Turn(0, (100, 90), 10, narration),
                 Turn(1, (90, 0), 90, narration)]
        ctx, posters = await self.fight_with_posters(turns=turns)
        self.assertGreater(len(self.history.documents[500]['combat_log']), 2000)

        view, button = self.log_button(posters[0])
        interaction = self.spectator_interaction(posters[0])
        await button.callback(interaction)

        interaction.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        call = interaction.followup.send.await_args
        self.assertIn('file', call.kwargs)
        self.assertTrue(call.kwargs['file'].filename.endswith('.txt'))

    async def test_el_boton_de_log_sigue_funcionando_tras_el_timeout(self):
        ctx, posters = await self.fight_with_posters()
        view, button = self.rematch_button(posters[0])
        self.assertTrue(self.persistent_log_views())

        await view.on_timeout()
        # La vista del log queda registrada como persistente en el bot.
        views = self.persistent_log_views()
        self.assertTrue(views)
        log_button = next(child for child in views[0].children
                          if child.label == 'Ver log de combate')
        interaction = self.spectator_interaction(posters[0])
        await log_button.callback(interaction)
        self.assertIn('Turno 1', interaction.followup.send.await_args.args[0])

    async def test_revancha_de_exhibicion_entre_humanos_convocada_por_tercero_no_da_xp(self):
        # El tercero (autor 42) convoca a dos humanos: sin XP ni en la pelea
        # ni en sus revanchas, aunque el clic lo haga un participante.
        leo = fake_member(456, 'Leo')
        martina_member = fake_member(123, 'Martina')
        ctx, posters = await self.fight_with_posters(args='<@123> <@456>',
                                                     mentions=[martina_member, leo])
        self.assertNotIn('xp_day', self.history.documents[500])
        self.assertNotIn('+100 XP', self.closing_embed(posters[0]).description)

        martina = self.martina_of(ctx)
        view, button = self.rematch_button(posters[0])
        interaction = SimpleNamespace(user=martina, message=posters[0], response=AsyncMock(),
                                      followup=SimpleNamespace(send=AsyncMock()))
        with self.fight_patches():
            await button.callback(interaction)
        rematch_doc = self.history.documents[posters[1].id]
        self.assertNotIn('xp_day', rematch_doc)
        self.assertNotIn('+100 XP', self.closing_embed(posters[1]).description)

        # El cierre de la revancha ofrece el log, pero no otra Revancha.
        rematch_view = self.closing_view(posters[1])
        self.assertIn('Ver log de combate', [b.label for b in rematch_view.children])
        self.assertNotIn('Revancha', [b.label for b in rematch_view.children])

    async def test_cuentas_con_mismo_apodo_quedan_distinguidas(self):
        sombra_a = fake_member(10, 'Sombra', name='sombra_a')
        sombra_b = fake_member(11, 'Sombra', name='sombra_b')
        ctx, posters = await self.fight_with_posters(args='<@10> <@11>',
                                                    mentions=[sombra_a, sombra_b])

        # Cartelera con etiquetas inequívocas (con markdown escapado).
        fields = ctx.send.call_args.kwargs['embed'].fields
        self.assertEqual([f.name for f in fields], ['sombra\\_a', 'sombra\\_b'])
        # Narración y marcador histórico con las mismas etiquetas.
        closing = self.closing_embed(posters[0])
        self.assertIn('sombra\\_a golpea a sombra\\_b', closing.description)
        self.assertIn('Historial cara a cara: sombra\\_a 1 – 0 sombra\\_b', closing.description)
        # Claves por ID e identidad histórica intactas.
        document = self.history.documents[500]
        self.assertEqual(document['winner'], {'key': 'user:10', 'name': 'sombra_a'})
        self.assertEqual(document['loser'], {'key': 'user:11', 'name': 'sombra_b'})

    async def test_cierre_indica_si_termino_por_ko_o_por_huida(self):
        ctx, posters = await self.fight_with_posters()
        closing = self.closing_embed(posters[0])
        self.assertIn('por KO', closing.title)
        self.assertIn('Turno 1', closing.description)

        fled = [Turn(1, (10, 32), 12, '{a} golpea a {d}', defender_fled=True)]
        ctx, posters = await self.fight_with_posters(turns=fled, message_id=501)
        closing = self.closing_embed(posters[0])
        self.assertIn('por huida', closing.title)
        self.assertIn('Turno 1', closing.description)
