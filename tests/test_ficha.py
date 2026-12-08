import unittest

from cogs.role_management import RoleManagement

FICHA = "ficha"


class Role:
    def __init__(self, name):
        self.name = name

    def __repr__(self):
        return f"Role({self.name!r})"


class Channel:
    def __init__(self, name):
        self.name = name
        self.messages = []

    async def send(self, content=None, **kwargs):
        self.messages.append(content)
        return None


class Member:
    def __init__(self, name, user_id, roles):
        self.name = name
        self.id = user_id
        self.mention = f"<@{user_id}>"
        self.roles = list(roles)
        self.add_calls = []
        self.remove_calls = []

    async def add_roles(self, role, **kwargs):
        self.add_calls.append(role)
        if role not in self.roles:
            self.roles.append(role)

    async def remove_roles(self, role, **kwargs):
        self.remove_calls.append(role)
        if role in self.roles:
            self.roles.remove(role)


class Guild:
    def __init__(self, roles, channels):
        self.roles = roles
        self.text_channels = channels
        self.channels = channels


class Message:
    def __init__(self, author, guild):
        self.author = author
        self.guild = guild


class Ctx:
    def __init__(self, author, guild):
        self.author = author
        self.message = Message(author, guild)
        self.guild = guild
        self.sent = []

    async def send(self, content=None, **kwargs):
        self.sent.append(content)
        return None


class TestSummonBot(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ficha_role = Role(FICHA)
        self.general = Channel("general")
        self.guild = Guild(
            roles=[Role("recorrido"), self.ficha_role, Role("tcg-flip")],
            channels=[Channel("recorrido"), self.general],
        )
        self.cog = RoleManagement(bot=None)

    def _ctx(self, has_ficha=False):
        roles = [self.ficha_role] if has_ficha else []
        author = Member("Ernesto", 111, roles)
        return Ctx(author, self.guild)

    async def _run(self, ctx, accion=None):
        if accion is None:
            await self.cog.summon_bot.callback(self.cog, ctx)
        else:
            await self.cog.summon_bot.callback(self.cog, ctx, accion=accion)
        return ctx

    async def test_sin_argumento_alterna_rol_ficha_propio(self):
        ctx = await self._run(self._ctx())
        self.assertIn(self.ficha_role, ctx.author.roles)
        self.assertEqual(ctx.author.add_calls, [self.ficha_role])

        ctx = await self._run(self._ctx(has_ficha=True))
        self.assertNotIn(self.ficha_role, ctx.author.roles)
        self.assertEqual(ctx.author.remove_calls, [self.ficha_role])

    async def test_activar_es_idempotente(self):
        ctx = await self._run(self._ctx(), accion="activar")
        self.assertIn(self.ficha_role, ctx.author.roles)
        self.assertEqual(ctx.author.add_calls, [self.ficha_role])

        ctx = await self._run(self._ctx(has_ficha=True), accion="activar")
        self.assertIn(self.ficha_role, ctx.author.roles)
        self.assertEqual(ctx.author.add_calls, [])

    async def test_activar_anuncia_solo_en_general_al_activar(self):
        ctx = await self._run(self._ctx(), accion="activar")
        self.assertTrue(self.general.messages)

        self.general.messages = []
        ctx = await self._run(self._ctx(has_ficha=True), accion="activar")
        self.assertEqual(self.general.messages, [])

    async def test_desactivar_es_idempotente(self):
        ctx = await self._run(self._ctx(has_ficha=True), accion="desactivar")
        self.assertNotIn(self.ficha_role, ctx.author.roles)
        self.assertEqual(ctx.author.remove_calls, [self.ficha_role])

        ctx = await self._run(self._ctx(), accion="desactivar")
        self.assertNotIn(self.ficha_role, ctx.author.roles)
        self.assertEqual(ctx.author.remove_calls, [])

    async def test_estado_solo_consulta(self):
        ctx = await self._run(self._ctx(has_ficha=True), accion="estado")
        self.assertIn(self.ficha_role, ctx.author.roles)
        self.assertEqual(ctx.author.add_calls, [])
        self.assertEqual(ctx.author.remove_calls, [])
        self.assertTrue(ctx.sent)

        ctx = await self._run(self._ctx(), accion="estado")
        self.assertNotIn(self.ficha_role, ctx.author.roles)
        self.assertEqual(ctx.author.add_calls, [])
        self.assertEqual(ctx.author.remove_calls, [])
        self.assertTrue(ctx.sent)

    async def test_accion_invalida_no_modifica_roles(self):
        ctx = await self._run(self._ctx(), accion="volar")
        self.assertNotIn(self.ficha_role, ctx.author.roles)
        self.assertEqual(ctx.author.add_calls, [])
        self.assertEqual(ctx.author.remove_calls, [])

        ctx = await self._run(self._ctx(has_ficha=True), accion="volar")
        self.assertIn(self.ficha_role, ctx.author.roles)
        self.assertEqual(ctx.author.add_calls, [])
        self.assertEqual(ctx.author.remove_calls, [])


if __name__ == "__main__":
    unittest.main()
