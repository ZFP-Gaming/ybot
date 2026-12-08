"""Serialización por guild de las conexiones de voz.

Reemplaza el monkey patch de ``VoiceClient.on_voice_server_update`` y el
guard de ``voice_connecting`` por un lock por guild que cubre todo el
ciclo: consultar/limpiar estado -> conectar o mover -> devolver cliente.
Sólo usa API pública (``guild.voice_client``, ``channel.connect``,
``move_to``, ``disconnect``).
"""

import asyncio
import logging

import discord
from pymongo.errors import PyMongoError

logger = logging.getLogger('discord')

CONNECT_TIMEOUT = 15
CONNECT_RETRIES = 1  # reintentos extra tras el primer intento fallido

# Locks por guild; se crean bajo demanda y viven mientras el proceso.
_guild_locks = {}

# Diagnóstico de señales VOICE_STATE_UPDATE / VOICE_SERVER_UPDATE por guild.
voice_signal_state = {}


def ficha_setting_key(guild_id):
    return f'ficha_autojoin:{guild_id}'


async def ficha_autojoin(member, channel, settings):
    """Only the automatic path is gated. Never move an existing client."""
    if member.bot or not any(role.name == 'ficha' for role in member.roles):
        return

    async def allowed():
        try:
            setting = await asyncio.to_thread(settings.find_one, {'_id': ficha_setting_key(member.guild.id)})
        except PyMongoError:
            logger.exception('Cannot read ficha setting for guild %s; skipping autojoin', member.guild.id)
            return False
        return ((setting is None or setting.get('enabled') is True)
                and member.voice is not None and member.voice.channel == channel)

    return await ensure_voice_connection(channel, autojoin_allowed=allowed)


def _get_guild_lock(guild_id):
    lock = _guild_locks.get(guild_id)
    if lock is None:
        lock = asyncio.Lock()
        _guild_locks[guild_id] = lock
    return lock


def _signal_summary(guild_id):
    signal_data = voice_signal_state.get(guild_id, {})
    return {
        'state_at': signal_data.get('state_at'),
        'state_channel': signal_data.get('state_channel'),
        'server_at': signal_data.get('server_at'),
        'endpoint': signal_data.get('endpoint'),
    }


async def _clear_stale_voice_state(guild):
    """Fuerza desconexión si Discord cree que seguimos en voz pero el cliente no está operativo."""
    stale_client = guild.voice_client
    if stale_client:
        try:
            await stale_client.disconnect(force=True)
        except Exception:
            logger.exception('Force disconnect failed while clearing stale voice client for guild %s', guild.id)
    me_voice = getattr(guild.me, 'voice', None)
    if me_voice and me_voice.channel:
        try:
            await guild.change_voice_state(channel=None)
        except Exception:
            logger.exception('Failed to clear lingering guild voice state for guild %s', guild.id)


async def ensure_voice_connection(channel, *, timeout=CONNECT_TIMEOUT, retries=CONNECT_RETRIES, autojoin_allowed=None):
    """Conecta o mueve al bot al canal de voz, serializado por guild.

    Adquiere el lock del guild antes de consultar o limpiar estado y lo
    mantiene hasta completar la conexión o el movimiento. Reevalúa el
    cliente al adquirir el lock para no duplicar conexiones concurrentes.
    """
    guild = channel.guild
    async with _get_guild_lock(guild.id):
        # Reevaluar el cliente dentro del lock: otra llamada pudo conectar.
        voice_client = guild.voice_client
        if voice_client and voice_client.is_connected():
            if autojoin_allowed is not None:
                return None
            if voice_client.channel != channel:
                await voice_client.move_to(channel)
            return voice_client

        me_voice_state = getattr(guild.me, 'voice', None)
        stale_registered_client = voice_client is not None and not voice_client.is_connected()
        if stale_registered_client or (me_voice_state and me_voice_state.channel):
            if autojoin_allowed is not None and not await autojoin_allowed():
                return None
            logger.info(
                'Clearing stale voice state before connecting guild %s stuck_channel=%s stale_client=%s',
                guild.id,
                me_voice_state.channel.id if me_voice_state and me_voice_state.channel else None,
                stale_registered_client,
            )
            await _clear_stale_voice_state(guild)
            await asyncio.sleep(1)

        attempts = 1 + max(0, retries)
        for attempt in range(1, attempts + 1):
            if autojoin_allowed is not None:
                if not await autojoin_allowed():
                    return None
                logger.info('Ficha autojoin: guild=%s channel=%s attempt=%s/%s',
                            guild.id, channel.name, attempt, attempts)
            try:
                return await channel.connect(timeout=timeout, reconnect=False)
            except discord.ConnectionClosed as exc:
                logger.warning('Voice handshake closed: guild=%s channel=%s code=%s attempt=%s/%s',
                               guild.id, channel.name, exc.code, attempt, attempts)
                if exc.code != 4006 or attempt == attempts:
                    return None
                # Discord invalidated the session. discord.py already sent a leave;
                # don't send another one, or resume the rejected session.
                await asyncio.sleep(2)
                me_voice = getattr(guild.me, 'voice', None)
                if guild.voice_client is not None or (me_voice and me_voice.channel):
                    logger.warning('Skipping fresh session: guild %s has not left voice', guild.id)
                    return None
            except asyncio.TimeoutError:
                logger.warning(
                    'Voice connect timed out for guild %s channel %s (attempt %s/%s); signals=%s; forcing cleanup and retrying',
                    guild.id,
                    channel.name,
                    attempt,
                    attempts,
                    _signal_summary(guild.id),
                )
                # _clear_stale_voice_state ya desconecta al cliente atascado:
                # no desconectamos dos veces.
                await _clear_stale_voice_state(guild)
                if attempt < attempts:
                    await asyncio.sleep(2)
            except IndexError:
                logger.exception(
                    'Voice connect failed with IndexError for guild %s channel %s (attempt %s/%s)',
                    guild.id,
                    channel.name,
                    attempt,
                    attempts,
                )
                if attempt < attempts:
                    await asyncio.sleep(1)
            except Exception:
                logger.exception(
                    'Voice connect failed for guild %s channel %s; signals=%s',
                    guild.id,
                    channel.name,
                    _signal_summary(guild.id),
                )
                return None
        logger.error(
            'Voice connect gave up for guild %s channel %s after %s attempts',
            guild.id,
            channel.name,
            attempts,
        )
        return None
