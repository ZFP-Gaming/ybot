import unittest

from pymongo.errors import PyMongoError

from cogs.role_management import RoleManagement


class Channel:
    def __init__(self, name):
        self.name = name
        self.messages = []

    async def send(self, content=None, **kwargs):
        self.messages.append(content)
        return None


class Member:
    def __init__(self, name, user_id, manage_guild=False):
        self.name = name
        self.id = user_id
        self.mention = f"<@{user_id}>"
        self.guild_permissions = type('Perms', (), {'manage_guild': manage_guild})()


class Guild:
    def __init__(self, guild_id=222, channels=None):
        self.id = guild_id
        self.text_channels = channels if channels is not None else []
        self.channels = self.text_channels


class Message:
    def __init__(self, author, guild):
        self.author = author
        self.guild = guild


class Ctx:
    prefix = 'y '

    def __init__(self, author, guild):
        self.author = author
        self.message = Message(author, guild)
        self.guild = guild
        self.sent = []

    async def send(self, content=None, **kwargs):
        self.sent.append(content)
        return None


class FakeCollection:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def update_one(self, filter, update, upsert=False):
        if self.fail:
            raise PyMongoError('db down')
        self.calls.append({'filter': filter, 'update': update, 'upsert': upsert})


class FakeBot:
    def __init__(self, collection):
        self.ficha_settings = collection


class TestSummonBot(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.collection = FakeCollection()
        self.cog = RoleManagement(bot=FakeBot(self.collection))
        self.guild = Guild(guild_id=777, channels=[Channel('general')])

    def _ctx(self, manage_guild=True, guild='default'):
        author = Member('Ernesto', 111, manage_guild=manage_guild)
        if guild == 'dm':
            return Ctx(author, None)
        return Ctx(author, self.guild if guild == 'default' else guild)

    async def _run(self, ctx, accion=None):
        if accion is None:
            await self.cog.summon_bot.callback(self.cog, ctx)
        else:
            await self.cog.summon_bot.callback(self.cog, ctx, accion=accion)
        return ctx

    def test_alias_ficha_conservado(self):
        self.assertIn('ficha', self.cog.summon_bot.aliases)
        self.assertNotIn('autojoin', self.cog.summon_bot.aliases)

    async def test_fuera_de_servidor_no_escribe_nada(self):
        ctx = await self._run(self._ctx(guild='dm'), accion='on')
        self.assertEqual(self.collection.calls, [])
        self.assertIn('servidor', ctx.sent[-1])

    async def test_sin_permiso_manage_guild_no_escribe_nada(self):
        ctx = await self._run(self._ctx(manage_guild=False), accion='on')
        self.assertEqual(self.collection.calls, [])
        self.assertIn('Administrar servidor', ctx.sent[-1])

    async def test_accion_invalida_no_escribe_nada(self):
        for accion in ('', 'volar', 'ON OFF'):
            ctx = await self._run(self._ctx(), accion=accion)
            self.assertEqual(self.collection.calls, [])
            self.assertIn('y ficha on', ctx.sent[-1])
            self.assertIn('y ficha off', ctx.sent[-1])

    async def test_on_persiste_documento_por_guild_con_upsert(self):
        ctx = await self._run(self._ctx(), accion='on')
        self.assertEqual(len(self.collection.calls), 1)
        call = self.collection.calls[0]
        self.assertEqual(call['filter'], {'_id': 'ficha_autojoin:777'})
        self.assertEqual(call['update'], {'$set': {'enabled': True}})
        self.assertTrue(call['upsert'])
        self.assertIn('activada', ctx.sent[-1])

    async def test_off_persiste_documento_por_guild_con_upsert(self):
        ctx = await self._run(self._ctx(), accion='off')
        call = self.collection.calls[0]
        self.assertEqual(call['filter'], {'_id': 'ficha_autojoin:777'})
        self.assertEqual(call['update'], {'$set': {'enabled': False}})
        self.assertTrue(call['upsert'])
        self.assertIn('desactivada', ctx.sent[-1])

    async def test_scope_por_guild_separa_documentos(self):
        otro_guild = Guild(guild_id=888)
        await self._run(self._ctx(), accion='on')
        await self._run(self._ctx(guild=otro_guild), accion='off')
        self.assertEqual(
            [c['filter'] for c in self.collection.calls],
            [{'_id': 'ficha_autojoin:777'}, {'_id': 'ficha_autojoin:888'}],
        )

    async def test_error_de_bd_mensaje_claro(self):
        self.cog = RoleManagement(bot=FakeBot(FakeCollection(fail=True)))
        with self.assertLogs('cogs.role_management', level='ERROR'):
            ctx = await self._run(self._ctx(), accion='on')
        self.assertIn('No pude guardar', ctx.sent[-1])

    async def test_no_toca_roles_ni_anuncia(self):
        ctx = self._ctx()
        await self._run(ctx, accion='on')
        for channel in self.guild.text_channels:
            self.assertEqual(channel.messages, [])


if __name__ == "__main__":
    unittest.main()
