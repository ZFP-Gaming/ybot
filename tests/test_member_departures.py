import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord
from discord.ext import commands


class MemberDepartureTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bot = commands.Bot(command_prefix='y ', intents=discord.Intents.none())
        self.addAsyncCleanup(self.bot.close)
        await self.bot.load_extension('cogs.member_departures')
        self.cog = self.bot.get_cog('MemberDepartures')
        self.entries = []
        self.audit_error = None
        self.guild = SimpleNamespace(audit_logs=Mock(side_effect=self.audit_logs))
        self.bot.get_guild = Mock(return_value=self.guild)
        sleeper = patch('cogs.member_departures.asyncio.sleep', new_callable=AsyncMock)
        self.sleep = sleeper.start()
        self.addCleanup(sleeper.stop)

    async def audit_logs(self, **kwargs):
        if self.audit_error:
            raise self.audit_error
        for entry in self.entries:
            yield entry

    def payload(self, is_bot=False):
        user = SimpleNamespace(id=42, bot=is_bot, send=AsyncMock())
        return SimpleNamespace(guild_id=123, user=user)

    def entry(self, action, user_id=42):
        return SimpleNamespace(action=action, target=SimpleNamespace(id=user_id))

    async def test_voluntary_departure_sends_exact_message(self):
        payload = self.payload()
        self.assertIn('on_raw_member_remove', dict(self.cog.get_listeners()))
        await self.cog.on_raw_member_remove(payload)
        self.sleep.assert_awaited_once_with(10)
        self.guild.audit_logs.assert_called_once()
        self.assertIsNotNone(self.guild.audit_logs.call_args.kwargs['after'])
        payload.user.send.assert_awaited_once_with('qué pasó? alguna mala cara?')

    async def test_ignores_bots(self):
        payload = self.payload(is_bot=True)
        await self.cog.on_raw_member_remove(payload)
        payload.user.send.assert_not_awaited()
        self.guild.audit_logs.assert_not_called()

    async def test_no_dm_after_kick(self):
        self.entries = [self.entry(discord.AuditLogAction.kick)]
        payload = self.payload()
        await self.cog.on_raw_member_remove(payload)
        payload.user.send.assert_not_awaited()

    async def test_no_dm_after_ban(self):
        self.entries = [self.entry(discord.AuditLogAction.ban)]
        payload = self.payload()
        await self.cog.on_raw_member_remove(payload)
        payload.user.send.assert_not_awaited()

    async def test_no_dm_during_prune(self):
        self.entries = [SimpleNamespace(action=discord.AuditLogAction.member_prune, target=None)]
        payload = self.payload()
        await self.cog.on_raw_member_remove(payload)
        payload.user.send.assert_not_awaited()

    async def test_other_users_moderation_does_not_block_dm(self):
        self.entries = [self.entry(discord.AuditLogAction.kick, user_id=99)]
        payload = self.payload()
        await self.cog.on_raw_member_remove(payload)
        payload.user.send.assert_awaited_once_with('qué pasó? alguna mala cara?')

    async def test_unknown_guild_does_not_send_dm(self):
        self.bot.get_guild.return_value = None
        payload = self.payload()
        await self.cog.on_raw_member_remove(payload)
        payload.user.send.assert_not_awaited()

    async def test_no_audit_access_does_not_send_dm(self):
        self.audit_error = discord.Forbidden(
            SimpleNamespace(status=403, reason='Forbidden'), 'Missing Permissions')
        payload = self.payload()
        with self.assertLogs('discord', level='WARNING'):
            await self.cog.on_raw_member_remove(payload)
        payload.user.send.assert_not_awaited()

    async def test_audit_lookup_failure_does_not_send_dm(self):
        self.audit_error = discord.HTTPException(
            SimpleNamespace(status=500, reason='Internal Server Error'), 'Server error')
        payload = self.payload()
        with self.assertLogs('discord', level='WARNING'):
            await self.cog.on_raw_member_remove(payload)
        payload.user.send.assert_not_awaited()

    async def test_closed_dms_do_not_raise(self):
        payload = self.payload()
        response = SimpleNamespace(status=403, reason='Forbidden')
        payload.user.send.side_effect = discord.Forbidden(
            response, {'code': 50007, 'message': 'Cannot send messages to this user'})
        with self.assertLogs('discord', level='INFO'):
            await self.cog.on_raw_member_remove(payload)
        payload.user.send.assert_awaited_once_with('qué pasó? alguna mala cara?')

    async def test_other_http_errors_do_not_raise(self):
        payload = self.payload()
        response = SimpleNamespace(status=500, reason='Internal Server Error')
        payload.user.send.side_effect = discord.HTTPException(response, 'Server error')
        with self.assertLogs('discord', level='WARNING'):
            await self.cog.on_raw_member_remove(payload)
        payload.user.send.assert_awaited_once_with('qué pasó? alguna mala cara?')
