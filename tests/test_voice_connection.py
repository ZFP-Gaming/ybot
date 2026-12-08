import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

import discord

import voice_connection

# Techo para esperas: falla rápido en vez de colgar si la serialización regresa.
TEST_TIMEOUT = 2
# Iteraciones de cesión del loop para garantizar que una tarea arrancó.
LOOP_YIELDS = 20


class FakeVoiceClient:
    def __init__(self, guild, channel, connected=True):
        self.guild = guild
        self.channel = channel
        self._connected = connected
        self.disconnect_calls = []
        self.move_calls = []

    def is_connected(self):
        return self._connected

    async def move_to(self, channel):
        self.move_calls.append(channel)
        self.channel = channel

    async def disconnect(self, force=False):
        self.disconnect_calls.append(force)
        self._connected = False
        if self in self.guild._voice_clients:
            self.guild._voice_clients.remove(self)


class FakeGuild:
    def __init__(self, guild_id):
        self.id = guild_id
        self._voice_clients = []
        self.me = SimpleNamespace(voice=None)
        self.voice_state_calls = []

    @property
    def voice_client(self):
        for client in self._voice_clients:
            return client
        return None

    async def change_voice_state(self, channel=None):
        self.voice_state_calls.append(channel)


class FakeChannel:
    def __init__(self, guild, name='canal', connect_impl=None):
        self.guild = guild
        self.name = name
        self.connect_calls = []
        self._connect_impl = connect_impl

    async def connect(self, timeout=None, reconnect=None):
        self.connect_calls.append({'timeout': timeout, 'reconnect': reconnect})
        if self._connect_impl is not None:
            return await self._connect_impl(self)
        client = FakeVoiceClient(self.guild, self)
        self.guild._voice_clients.append(client)
        return client


class TestEnsureVoiceConnection(unittest.TestCase):
    """Tests sin concurrencia: se mockea asyncio.sleep para no esperar de verdad."""

    def _mock_sleep(self):
        return mock.patch.object(voice_connection.asyncio, 'sleep', new=mock.AsyncMock())

    def test_sesion_invalida_reintenta_una_vez_sin_reanudar(self):
        guild = FakeGuild(30)
        channel = FakeChannel(guild)
        client = FakeVoiceClient(guild, channel)
        channel._connect_impl = mock.AsyncMock(side_effect=[
            discord.ConnectionClosed(None, shard_id=None, code=4006), client,
        ])
        with self._mock_sleep():
            self.assertIs(asyncio.run(voice_connection.ensure_voice_connection(channel)), client)
        self.assertEqual(channel.connect_calls, [{'timeout': 15, 'reconnect': False}] * 2)

    def test_cierre_no_entra_en_bucle_ni_reconecta_tras_expulsion(self):
        for code, expected in ((4006, 2), (4014, 1), (4021, 1)):
            channel = FakeChannel(FakeGuild(31), connect_impl=mock.AsyncMock(
                side_effect=discord.ConnectionClosed(None, shard_id=None, code=code)))
            with self._mock_sleep():
                self.assertIsNone(asyncio.run(voice_connection.ensure_voice_connection(channel)))
            self.assertEqual(len(channel.connect_calls), expected)

    def test_sesion_invalida_no_reentra_sin_confirmar_la_salida(self):
        guild = FakeGuild(35)
        channel = FakeChannel(guild)

        async def rejected(channel):
            guild.me.voice = SimpleNamespace(channel=channel)
            raise discord.ConnectionClosed(None, shard_id=None, code=4006)

        channel._connect_impl = rejected
        with self._mock_sleep():
            self.assertIsNone(asyncio.run(voice_connection.ensure_voice_connection(channel)))
        self.assertEqual(len(channel.connect_calls), 1)
        self.assertEqual(guild.voice_state_calls, [])

    def test_ficha_lee_interruptor_antes_de_autoconectar(self):
        guild = FakeGuild(32)
        channel = FakeChannel(guild)
        member = SimpleNamespace(bot=False, roles=[SimpleNamespace(name='ficha')], guild=guild,
                                 voice=SimpleNamespace(channel=channel))
        settings = mock.Mock()
        settings.find_one.side_effect = [{'enabled': False}, None]
        self.assertIsNone(asyncio.run(voice_connection.ficha_autojoin(member, channel, settings)))
        self.assertEqual(channel.connect_calls, [])
        self.assertIsNotNone(asyncio.run(voice_connection.ficha_autojoin(member, channel, settings)))
        self.assertEqual(len(channel.connect_calls), 1)
        self.assertEqual(settings.find_one.call_args_list, [mock.call({'_id': 'ficha_autojoin:32'})] * 2)

    def test_apagar_ficha_durante_4006_impide_segundo_intento(self):
        guild = FakeGuild(33)
        channel = FakeChannel(guild, connect_impl=mock.AsyncMock(
            side_effect=discord.ConnectionClosed(None, shard_id=None, code=4006)))
        member = SimpleNamespace(bot=False, roles=[SimpleNamespace(name='ficha')], guild=guild,
                                 voice=SimpleNamespace(channel=channel))
        settings = mock.Mock()
        settings.find_one.side_effect = [{'enabled': True}, {'enabled': False}]
        with self._mock_sleep():
            self.assertIsNone(asyncio.run(voice_connection.ficha_autojoin(member, channel, settings)))
        self.assertEqual(len(channel.connect_calls), 1)

    def test_ficha_no_mueve_una_conexion_que_gano_la_carrera(self):
        guild = FakeGuild(34)
        channel = FakeChannel(guild)
        other = FakeVoiceClient(guild, FakeChannel(guild))
        guild._voice_clients.append(other)
        member = SimpleNamespace(bot=False, roles=[SimpleNamespace(name='ficha')], guild=guild,
                                 voice=SimpleNamespace(channel=channel))
        self.assertIsNone(asyncio.run(voice_connection.ficha_autojoin(member, channel, mock.Mock())))
        self.assertEqual(other.move_calls, [])
        self.assertEqual(channel.connect_calls, [])

    def test_reevalua_cliente_existente_y_mueve_si_canal_distinto(self):
        guild = FakeGuild(2)
        canal_viejo = FakeChannel(guild, name='viejo')
        canal_nuevo = FakeChannel(guild, name='nuevo')
        cliente = FakeVoiceClient(guild, canal_viejo)
        guild._voice_clients.append(cliente)

        result = asyncio.run(voice_connection.ensure_voice_connection(canal_nuevo))

        self.assertIs(result, cliente)
        self.assertEqual(len(canal_nuevo.connect_calls), 0)
        self.assertEqual(cliente.move_calls, [canal_nuevo])
        self.assertIs(cliente.channel, canal_nuevo)

    def test_limpia_cliente_registrado_desconectado_con_me_voice_none(self):
        guild = FakeGuild(3)
        guild.me.voice = None
        channel = FakeChannel(guild)
        cliente_muerto = FakeVoiceClient(guild, channel, connected=False)
        guild._voice_clients.append(cliente_muerto)

        with self._mock_sleep():
            result = asyncio.run(voice_connection.ensure_voice_connection(channel))

        self.assertEqual(cliente_muerto.disconnect_calls, [True])
        self.assertEqual(len(channel.connect_calls), 1)
        self.assertIsNot(result, cliente_muerto)
        self.assertTrue(result.is_connected())

    def test_limpia_estado_de_guild_sin_cliente(self):
        guild = FakeGuild(4)
        guild.me.voice = SimpleNamespace(channel=SimpleNamespace(id=99))
        channel = FakeChannel(guild)

        with self._mock_sleep():
            result = asyncio.run(voice_connection.ensure_voice_connection(channel))

        self.assertEqual(guild.voice_state_calls, [None])
        self.assertEqual(len(channel.connect_calls), 1)
        self.assertTrue(result.is_connected())

    def test_reintento_acotado_en_timeout_sin_dormir_al_final(self):
        guild = FakeGuild(5)
        channel = FakeChannel(guild)

        async def always_timeout(chan):
            raise asyncio.TimeoutError()

        channel._connect_impl = always_timeout

        with self._mock_sleep() as sleep_mock:
            result = asyncio.run(voice_connection.ensure_voice_connection(channel))

        self.assertIsNone(result)
        self.assertEqual(len(channel.connect_calls), 2)
        # Sólo duerme entre intentos, no tras el último.
        sleep_mock.assert_called_once_with(2)

    def test_no_desconecta_dos_veces_al_cliente_atascado_tras_timeout(self):
        guild = FakeGuild(6)
        channel = FakeChannel(guild)
        atascado = FakeVoiceClient(guild, channel, connected=False)

        async def timeout_registrando_cliente(chan):
            if not chan.connect_calls[:-1]:
                # Sólo el primer intento deja un cliente atascado registrado.
                chan.guild._voice_clients.append(atascado)
            raise asyncio.TimeoutError()

        channel._connect_impl = timeout_registrando_cliente

        with self._mock_sleep():
            result = asyncio.run(voice_connection.ensure_voice_connection(channel))

        self.assertIsNone(result)
        self.assertEqual(len(channel.connect_calls), 2)
        self.assertEqual(atascado.disconnect_calls, [True])

    def test_error_generico_no_reintenta(self):
        guild = FakeGuild(7)
        channel = FakeChannel(guild)

        async def always_fail(chan):
            raise RuntimeError('boom')

        channel._connect_impl = always_fail

        result = asyncio.run(voice_connection.ensure_voice_connection(channel))

        self.assertIsNone(result)
        self.assertEqual(len(channel.connect_calls), 1)


class TestEnsureVoiceConnectionConcurrencia(unittest.TestCase):
    """Tests de concurrencia: Events y wait_for acotado, sin mockear asyncio.sleep."""

    def test_mismo_guild_segunda_llamada_espera_al_connect_en_curso(self):
        async def run():
            guild = FakeGuild(1)
            channel = FakeChannel(guild)
            entered = asyncio.Event()
            release = asyncio.Event()

            async def connect_con_cliente_medio(chan):
                # Cliente registrado pero aún no conectado mientras connect está en curso.
                medio = FakeVoiceClient(chan.guild, chan, connected=False)
                chan.guild._voice_clients.append(medio)
                entered.set()
                await asyncio.wait_for(release.wait(), TEST_TIMEOUT)
                medio._connected = True
                return medio

            channel._connect_impl = connect_con_cliente_medio

            primera = asyncio.create_task(
                voice_connection.ensure_voice_connection(channel)
            )
            await asyncio.wait_for(entered.wait(), TEST_TIMEOUT)
            self.assertFalse(primera.done())

            segunda = asyncio.create_task(
                voice_connection.ensure_voice_connection(channel)
            )
            # Garantiza que la segunda arrancó y quedó bloqueada antes de liberar.
            for _ in range(LOOP_YIELDS):
                await asyncio.sleep(0)
            self.assertFalse(segunda.done())
            # Bloqueada por el lock: no limpió estado ni conectó por su cuenta.
            self.assertEqual(len(channel.connect_calls), 1)
            self.assertEqual(guild._voice_clients[0].disconnect_calls, [])

            release.set()
            return await asyncio.wait_for(
                asyncio.gather(primera, segunda), TEST_TIMEOUT
            )

        resultado_primera, resultado_segunda = asyncio.run(run())
        self.assertIs(resultado_primera, resultado_segunda)
        self.assertTrue(resultado_primera.is_connected())
        self.assertEqual(len(resultado_primera.guild._voice_clients), 1)

    def test_mismo_guild_no_limpia_me_voice_publicado_por_connect_en_curso(self):
        async def run():
            guild = FakeGuild(8)
            channel = FakeChannel(guild)
            entered = asyncio.Event()
            release = asyncio.Event()

            async def connect_publicando_me_voice(chan):
                chan.guild.me.voice = SimpleNamespace(channel=chan)
                entered.set()
                await asyncio.wait_for(release.wait(), TEST_TIMEOUT)
                client = FakeVoiceClient(chan.guild, chan)
                chan.guild._voice_clients.append(client)
                return client

            channel._connect_impl = connect_publicando_me_voice

            primera = asyncio.create_task(
                voice_connection.ensure_voice_connection(channel)
            )
            await asyncio.wait_for(entered.wait(), TEST_TIMEOUT)
            self.assertFalse(primera.done())

            segunda = asyncio.create_task(
                voice_connection.ensure_voice_connection(channel)
            )
            for _ in range(LOOP_YIELDS):
                await asyncio.sleep(0)
            self.assertFalse(segunda.done())
            # Bloqueada por el lock: no limpió el estado publicado por la primera.
            self.assertEqual(len(channel.connect_calls), 1)
            self.assertEqual(guild.voice_state_calls, [])

            release.set()
            return await asyncio.wait_for(
                asyncio.gather(primera, segunda), TEST_TIMEOUT
            )

        resultado_primera, resultado_segunda = asyncio.run(run())
        self.assertIs(resultado_primera, resultado_segunda)
        self.assertTrue(resultado_primera.is_connected())
        self.assertEqual(len(resultado_primera.guild._voice_clients), 1)

    def test_guilds_distintos_conectan_en_paralelo(self):
        async def run():
            guild_a = FakeGuild(9)
            guild_b = FakeGuild(10)
            canal_a = FakeChannel(guild_a, name='a')
            canal_b = FakeChannel(guild_b, name='b')
            entered_a = asyncio.Event()
            entered_b = asyncio.Event()
            release = asyncio.Event()

            def connect_bloqueante(entered):
                async def impl(chan):
                    entered.set()
                    await asyncio.wait_for(release.wait(), TEST_TIMEOUT)
                    client = FakeVoiceClient(chan.guild, chan)
                    chan.guild._voice_clients.append(client)
                    return client

                return impl

            canal_a._connect_impl = connect_bloqueante(entered_a)
            canal_b._connect_impl = connect_bloqueante(entered_b)

            tarea_a = asyncio.create_task(
                voice_connection.ensure_voice_connection(canal_a)
            )
            tarea_b = asyncio.create_task(
                voice_connection.ensure_voice_connection(canal_b)
            )
            # Ambos connect deben entrar antes de liberar: locks por guild,
            # no un lock global.
            await asyncio.wait_for(entered_a.wait(), TEST_TIMEOUT)
            await asyncio.wait_for(entered_b.wait(), TEST_TIMEOUT)

            release.set()
            return await asyncio.wait_for(
                asyncio.gather(tarea_a, tarea_b), TEST_TIMEOUT
            )

        cliente_a, cliente_b = asyncio.run(run())
        self.assertIsNot(cliente_a, cliente_b)
        self.assertTrue(cliente_a.is_connected())
        self.assertTrue(cliente_b.is_connected())


class TestSinMonkeyPatch(unittest.TestCase):
    def test_importar_helper_no_parchea_voice_client(self):
        # El helper no debe tocar métodos de VoiceClient.
        self.assertEqual(
            discord.voice_client.VoiceClient.on_voice_server_update.__name__,
            'on_voice_server_update',
        )
        self.assertFalse(hasattr(voice_connection, '_safe_voice_server_update'))


if __name__ == '__main__':
    unittest.main()
