import asyncio
import logging
from datetime import timedelta

import discord
from discord.ext import commands


logger = logging.getLogger('discord')
AUDIT_GRACE_SECONDS = 10
AUDIT_LOOKBACK = timedelta(seconds=30)


class MemberDepartures(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def is_voluntary_departure(self, payload):
        guild = self.bot.get_guild(payload.guild_id)
        if guild is None:
            return False

        # Discord reports voluntary departures, expulsions and bans identically.
        # Give moderation actions time to appear in the audit log.
        after = discord.utils.utcnow() - AUDIT_LOOKBACK
        joined_at = getattr(payload.user, 'joined_at', None)
        if joined_at is not None:
            after = max(after, joined_at)

        await asyncio.sleep(AUDIT_GRACE_SECONDS)

        try:
            async for entry in guild.audit_logs(limit=None, after=after, oldest_first=True):
                if entry.action == discord.AuditLogAction.member_prune:
                    # Prune entries do not identify individual removed members.
                    return False
                if entry.action in (discord.AuditLogAction.kick, discord.AuditLogAction.ban):
                    if getattr(entry.target, 'id', None) == payload.user.id:
                        return False
        except discord.HTTPException:
            # Without audit access, do not risk messaging a moderated user.
            logger.warning('No se pudo verificar la salida: guild=%s user=%s',
                           payload.guild_id, payload.user.id, exc_info=True)
            return False

        return True

    @commands.Cog.listener()
    async def on_raw_member_remove(self, payload: discord.RawMemberRemoveEvent):
        user = payload.user
        if user.bot or not await self.is_voluntary_departure(payload):
            return

        try:
            await user.send('qué pasó? alguna mala cara?')
        except discord.Forbidden:
            logger.info('No se pudo enviar DM de despedida: guild=%s user=%s',
                        payload.guild_id, user.id)
        except discord.HTTPException:
            logger.warning('Falló el DM de despedida: guild=%s user=%s',
                           payload.guild_id, user.id, exc_info=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(MemberDepartures(bot))
