import asyncio
import logging
import math
import random
import re
import secrets
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from io import BytesIO

import discord
from discord.ext import commands
from pymongo.errors import PyMongoError

from battle_card import render_battle_card
from class_picker import ClassPicker
from deathbattle import MAX_HP, battle_with_effects, simulate_battle, starting_hp
from deathbattle_equipment import BALANCE_VERSION, EquipmentStore, GearBusy, ITEMS, equipped_item
from deathbattle_honors import HONORS, rivalry, unlocked
from deathbattle_levels import DAILY_WINS, WIN_XP, progress
from deathbattle_profiles import (AKATSUKI_CLASS, BATTLE_CLASSES, available_classes,
                                  battle_scope, class_offer, equipped_class, grant_buff, signature_key)
from leaderboard import send_ranking
from level_card import level_embed
from signature_editor import SignatureEditor

logger = logging.getLogger(__name__)

REMATCH_TIMEOUT = 300
SECOND_SIGNATURE_LEVEL = 50
CLASS_ADMIN_ID = 134686670535524352
CHAMPION_ROLE = '🇨🇱 campeón chileno'
CHAMPION_PROTECTION = timedelta(hours=1)  # El titular no acumula rachas en su contra.
TITLE_DEFENSES = 2  # Desafíos elegibles consecutivos que un retador debe ganar.
VICTORY_EMOJIS = {
    121417708469223428: 'CARRY',
    343505884862873601: '5munismo',
}
USER_MENTION = re.compile(r'<@!?(\d+)>')


def fighter_key(name, member):
    return f'user:{member.id}' if member is not None else f'name:{name.casefold()}'


def display_text(name):
    return discord.utils.escape_mentions(discord.utils.escape_markdown(name, ignore_links=False))


def resolve_fighter(argument, mentions):
    if isinstance(argument, discord.Member):
        return argument.display_name, argument
    name = ' '.join(argument.split())
    mention = USER_MENTION.fullmatch(name)
    if mention:
        member = next((m for m in mentions if m.id == int(mention[1])), None)
        if member is None:
            raise ValueError('No encontré a ese usuario. Selecciónalo desde las menciones de Discord.')
        return member.display_name, member
    if not 1 <= len(name) <= 64 or '<' in name or '>' in name:
        raise ValueError('Usa una mención de usuario o un nombre de entre 1 y 64 caracteres sin < ni >.')
    return name, None


def resolve_battle_rival(token, mentions):
    name = token[1:-1].strip()
    if USER_MENTION.fullmatch(token):
        return resolve_fighter(token, mentions)
    # Discord también delimita roles, canales, emojis, fechas y comandos con < >.
    if name.startswith('@') or re.fullmatch(r'#\d+|a?:\w+:\d+|t:-?\d+(?::\w)?|/[^:]+:\d+', name):
        raise ValueError('Menciona a un usuario o escribe un personaje, por ejemplo `<la pala>`.')
    return resolve_fighter(name, mentions)


async def read_avatar(member):
    if member is not None:
        try:
            return await member.display_avatar.replace(size=512, format='png').read()
        except discord.HTTPException:
            pass  # La cartelera usa iniciales cuando el avatar no está disponible.
    return None


def scoreboard(names, hp, title, narration, maximum=None):
    embed = discord.Embed(title=title, description=narration)
    for name, health, cap in zip(names, hp, maximum or (MAX_HP, MAX_HP)):
        embed.add_field(name=name, value=f'{health}/{cap} PV')
    embed.set_image(url='attachment://deathbattle.png')
    return embed


def usage(ctx):
    return (f'Usa `{ctx.prefix}pelea @usuario` para desafiarlo. Para cada rival, '
            'selecciona una mención de usuario o escribe un personaje entre < >. '
            f'Ejemplo: `{ctx.prefix}pelea @ernesto <la pala>`.')


def winrate_usage(ctx):
    return (f'Uso: `{ctx.prefix}winrate`, `{ctx.prefix}winrate @usuario` o '
            f'`{ctx.prefix}winrate "Mago Lunar"`.')


def nivel_usage(ctx):
    return f'Uso: `{ctx.prefix}{ctx.invoked_with}` o `{ctx.prefix}{ctx.invoked_with} @usuario`.'


def xp_projection(scope, winner_key):
    """Pipeline que agrupa las victorias con XP del ganador por rival y día UTC."""
    return [
        {'$match': {'scope': scope, 'winner.key': winner_key, 'xp_day': {'$exists': True}}},
        {'$group': {'_id': {'loser': '$loser.key', 'day': '$xp_day'}, 'wins': {'$sum': 1}}},
    ]


def projected_xp(rows):
    """XP bruta de una proyección: como máximo DAILY_WINS victorias por grupo."""
    return sum(min(DAILY_WINS, row['wins']) * WIN_XP for row in rows)


def is_bot(member):
    return getattr(member, 'bot', False)


class CombatLogView(discord.ui.View):
    def __init__(self, combat_log=None, *, timeout=REMATCH_TIMEOUT):
        super().__init__(timeout=timeout)
        self.combat_log = combat_log

    @discord.ui.button(label='Ver log de combate', style=discord.ButtonStyle.secondary,
                       custom_id='deathbattle:combat_log')
    async def show_log(self, interaction, button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        text = self.combat_log
        if text is None:  # El botón persistente recupera el log después de expirar la vista o reiniciar.
            try:
                result = await asyncio.to_thread(interaction.client.deathbattle_history.find_one,
                                                 {'poster_id': interaction.message.id}, {'combat_log': 1})
                text = result.get('combat_log') if result else None
            except PyMongoError:
                logger.exception('No pude leer el log de la cartelera %s', interaction.message.id)
                await interaction.followup.send('No pude consultar el log. Intenta de nuevo más tarde.', ephemeral=True)
                return
        if not text:
            await interaction.followup.send('No hay un log guardado para esta pelea.', ephemeral=True)
        elif len(text.encode('utf-16-le')) // 2 <= 2000:
            await interaction.followup.send(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
        else:
            with BytesIO(text.encode('utf-8')) as data:
                await interaction.followup.send(file=discord.File(data, filename='combate.txt'), ephemeral=True)


class RematchView(CombatLogView):
    """Botón de Revancha del cierre: una sola por comando y sólo para los
    participantes humanos originales. Comparte el bloqueo por canal con el
    comando `pelea`, conserva rivales, orden y reglas de XP de la pelea
    original, y no menciona a nadie ni construye comandos como texto."""

    def __init__(self, cog, ctx, fighters, names, combat_log, original_winner):
        self.original_winner = original_winner
        super().__init__(combat_log)
        self.cog = cog
        self.ctx = ctx
        self.fighters = fighters
        self.names = names
        self.message = None
        self.used = False
        # Consultar el log no prolonga el plazo de la revancha.
        self.deadline = asyncio.get_running_loop().time() + REMATCH_TIMEOUT
        self.humans = {member.id for _, member in fighters
                       if member is not None and not is_bot(member)}
        button = discord.ui.Button(label='Revancha', emoji='🔁',
                                   style=discord.ButtonStyle.primary)
        button.callback = self.rematch
        self.add_item(button)

    async def _deny(self, interaction, text):
        try:
            await interaction.response.send_message(text, ephemeral=True)
        except discord.HTTPException:
            logger.warning('No pude responder al clic en Revancha')

    async def rematch(self, interaction):
        if interaction.user.id not in self.humans:
            await self._deny(interaction, 'Sólo los participantes humanos de esta pelea pueden pedir la revancha.')
            return
        if asyncio.get_running_loop().time() >= self.deadline:
            await self._deny(interaction, 'Ya pasó el plazo para pedir la revancha.')
            return
        if self.used:
            await self._deny(interaction, 'Esta pelea ya tuvo su revancha.')
            return
        # Mismo bloqueo por canal que el comando: la clave del semáforo es el canal.
        semaphore_message = interaction.message if interaction.message is not None else self.ctx.message
        max_concurrency = self.cog.battle._max_concurrency
        try:
            await max_concurrency.acquire(semaphore_message)
        except commands.MaxConcurrencyReached:
            await self._deny(interaction,
                             'Ya hay un combate en este canal. Espera a que termine para pedir la revancha.')
            return
        self.used = True
        try:
            await interaction.response.defer()
            # Conserva rivales, orden y etiquetas; la elegibilidad de XP se
            # sigue evaluando con el autor del comando original, así que una
            # exhibición convocada por un tercero nunca se convierte en duelo
            # con XP. El registro usa el id de la nueva cartelera, único por
            # revancha.
            await self.cog._fight(self.ctx, self.fighters, names=self.names, challenger_id=interaction.user.id,
                                  original_winner=self.original_winner)
        except Exception:
            logger.exception('No pude iniciar la revancha de la pelea %s', self.ctx.message.id)
            try:
                await interaction.followup.send(
                    'No pude completar la revancha. Usa el comando para iniciar otra pelea.', ephemeral=True)
            except discord.HTTPException:
                logger.warning('No pude avisar del fallo de la revancha de %s', self.ctx.message.id)
        finally:
            await max_concurrency.release(semaphore_message)
        self.stop()
        await self._remove_rematch()

    async def _remove_rematch(self):
        if self.message is None:
            return
        try:
            await self.message.edit(view=CombatLogView(self.combat_log))
        except discord.HTTPException:
            logger.warning('No pude retirar el botón de Revancha de %s', self.ctx.message.id)

    async def on_timeout(self):
        await self._remove_rematch()


class DuelConsent(discord.ui.View):
    def __init__(self, challenger, rival):
        super().__init__(timeout=60)
        self.challenger = challenger
        self.rival = rival
        self.accepted = False

    @discord.ui.button(label='Aceptar duelo', style=discord.ButtonStyle.success)
    async def accept(self, interaction, button):
        if interaction.user.id != self.rival:
            await interaction.response.send_message('Solo el rival puede aceptar.', ephemeral=True)
            return
        if self.is_finished():
            await interaction.response.send_message('El desafío ya terminó.', ephemeral=True)
            return
        self.accepted = True
        self.stop()
        await interaction.response.edit_message(content='⚔️ ¡Duelo aceptado!', view=None)

    @discord.ui.button(label='Cancelar', style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction, button):
        if interaction.user.id not in (self.challenger, self.rival):
            await interaction.response.send_message('Solo los participantes pueden cancelar.', ephemeral=True)
            return
        if self.is_finished():
            await interaction.response.send_message('El desafío ya terminó.', ephemeral=True)
            return
        self.stop()
        await interaction.response.edit_message(content='Desafío cancelado.', view=None)


class DeathBattle(commands.Cog):
    def __init__(self, history, signatures, champions, equipment=None):
        self.history = history
        self.signatures = signatures
        self.champions = champions
        self.equipment = EquipmentStore(equipment, history) if equipment is not None else None
        self._fighters_busy = set()
        self._pending_duels = set()
        self._result_locks = defaultdict(asyncio.Lock)
        self.persistent_log = CombatLogView(timeout=None)

    def cog_unload(self):
        self.persistent_log.stop()

    async def player_progress(self, scope, user_id):
        pipeline = xp_projection(scope, f'user:{user_id}')
        rows = await asyncio.to_thread(lambda: list(self.history.aggregate(pipeline)))
        bonus = await self.equipment_xp(scope, user_id)
        return progress(projected_xp(rows) + bonus)

    async def equipment_xp(self, scope, user_id):
        if self.equipment is None:
            return 0
        return await asyncio.to_thread(self.equipment.bonus_xp, signature_key(scope, user_id))

    @commands.hybrid_command()
    @commands.guild_only()
    async def equipo(self, ctx, jugador: discord.Member = None):
        """Consulta el equipo, inventario y colección de Death Battle."""
        if self.equipment is None:
            await ctx.send('El equipamiento no está disponible.')
            return
        member = jugador or ctx.author
        if is_bot(member):
            await ctx.send('Los bots no tienen equipo.')
            return
        try:
            state = await asyncio.to_thread(self.equipment.profile, signature_key(battle_scope(ctx), member.id))
        except PyMongoError:
            await ctx.send('No pude consultar el equipo.')
            return
        active = equipped_item(state)
        lines = [f'🎒 Equipo de **{display_text(member.display_name)}**',
                 f'Equipado: {ITEMS[active].name if active else "ninguno"}',
                 f'Colección: {len(state["collected"])} / {len(ITEMS)}']
        for key, item in ITEMS.items():
            copies = state['inventory'].get(key, [])
            label = ('usos: ' + ', '.join(map(str, copies))) if copies else (
                'agotado' if key in state['collected'] else 'por descubrir')
            lines.append(f'{item.name} · `{key}` · {label}\n{item.description}')
        lines.append(f'Usa `{ctx.prefix}equipar <ID>` o `{ctx.prefix}equipar ninguno`.')
        await ctx.send('\n'.join(lines), allowed_mentions=discord.AllowedMentions.none())

    @commands.hybrid_command()
    @commands.guild_only()
    async def equipar(self, ctx, objeto: str):
        """Equipa un objeto de tu inventario por ID o usa ninguno."""
        if self.equipment is None:
            await ctx.send('El equipamiento no está disponible.')
            return
        key = objeto.casefold().strip()
        if key not in ITEMS and key != 'ninguno':
            await ctx.send('IDs disponibles: ' + ', '.join(ITEMS) + ', ninguno.')
            return
        item = None if key == 'ninguno' else key
        try:
            ok = await asyncio.to_thread(self.equipment.equip, signature_key(battle_scope(ctx), ctx.author.id), item)
        except GearBusy as exc:
            await ctx.send(str(exc))
            return
        except PyMongoError:
            await ctx.send('No pude cambiar el equipo.')
            return
        if not ok:
            await ctx.send('No tienes una copia con durabilidad disponible.')
        else:
            await ctx.send(f'Equipado: {ITEMS[item].name if item else "ninguno"}.')

    @commands.hybrid_command()
    @commands.guild_only()
    @commands.cooldown(1, 10, commands.BucketType.user)
    async def duelo(self, ctx, rival: discord.Member):
        """Desafío consentido con equipamiento y loot, sin disputa por la corona."""
        if self.equipment is None:
            await ctx.send('El equipamiento no está disponible.')
            return
        if rival.id == ctx.author.id or is_bot(rival) or is_bot(ctx.author):
            await ctx.send('Elige otro jugador humano.')
            return
        scope = battle_scope(ctx)
        keys = [(scope, member.id) for member in (ctx.author, rival)]
        if any(key in self._pending_duels or key in self._fighters_busy for key in keys):
            await ctx.send('Uno de los jugadores ya tiene un desafío o combate pendiente.')
            return
        self._pending_duels.update(keys)
        view = DuelConsent(ctx.author.id, rival.id)
        try:
            invite = await ctx.send(
                f'{rival.mention}, {display_text(ctx.author.display_name)} te desafía a un duelo con equipo. '
                'Al aceptar se fijará tu equipo y podrá gastar un uso. No disputa la corona.',
                view=view, allowed_mentions=discord.AllowedMentions(users=[rival], roles=False, everyone=False))
            if await view.wait():
                await invite.edit(content='El desafío expiró.', view=None)
            if not view.accepted:
                return
            if ctx.guild.get_member(rival.id) is None or ctx.guild.get_member(ctx.author.id) is None:
                await ctx.send('Los dos jugadores deben seguir en el servidor.')
                return
            semaphore = self.battle._max_concurrency
            try:
                await semaphore.acquire(ctx.message)
            except commands.MaxConcurrencyReached:
                await ctx.send('Ya hay un combate en este canal. Intenta otra vez.')
                return
            try:
                fighters = [(m.display_name, m) for m in (ctx.author, rival)]
                names = tuple(n for n, _ in fighters)
                if names[0].casefold() == names[1].casefold():
                    names = (ctx.author.name, rival.name)
                await self._fight(ctx, fighters, names=names, challenger_id=ctx.author.id, consented=True)
            finally:
                await semaphore.release(ctx.message)
        finally:
            view.stop()
            self._pending_duels.difference_update(keys)

    @commands.hybrid_command(aliases=['firma', 'signature', 'signaturemove'])
    async def personalizar(self, ctx):
        """Abre el editor de tus movimientos personales de Death Battle."""
        scope, user_id = battle_scope(ctx), ctx.author.id
        key = signature_key(scope, user_id)
        try:
            estado, profile = await asyncio.gather(
                self.player_progress(scope, user_id),
                asyncio.to_thread(self.signatures.find_one, {'_id': key}))
        except PyMongoError:
            logger.exception('Error al abrir el editor de movimientos')
            await ctx.send('No pude consultar tus movimientos. Intenta de nuevo más tarde.')
            return
        slots = 2 if estado.level >= SECOND_SIGNATURE_LEVEL else 1

        async def save(names):
            await asyncio.to_thread(self.signatures.update_one, {'_id': key},
                                    {'$set': {'moves': names[:slots]}}, upsert=True)

        hint = ('Puedes nombrar dos movimientos.' if slots == 2 else
                f'Puedes nombrar un movimiento. El segundo se desbloquea en el nivel {SECOND_SIGNATURE_LEVEL}.')
        names = (profile or {}).get('moves', [])
        await ctx.send(hint, view=SignatureEditor(user_id, names, slots, save))

    @commands.hybrid_command(aliases=['elegir'], usage='[@usuario clase]')
    async def clase(self, ctx, *, opcion=''):
        """Usa un Currículum Vitae para elegir una clase de Death Battle."""
        try:
            if opcion.strip():
                await self.assign_class(ctx, opcion)
                return
            key = signature_key(battle_scope(ctx), ctx.author.id)
            profile = await asyncio.to_thread(self.signatures.find_one, {'_id': key}) or {}
        except PyMongoError:
            logger.exception('Error al consultar o guardar la clase')
            await ctx.send('No pude consultar o guardar tu clase. Intenta de nuevo más tarde.')
            return
        current = equipped_class(ctx.author.id, profile.get('class'))
        cv = profile.get('cv', 0)
        summary = f'Tu clase: **{current or "ninguna"}**. 📄 Currículum Vitae en tu inventario: **{cv}**.'
        if cv < 1:
            await ctx.send(f'{summary}\nCada victoria tiene un 5 % de probabilidad de darte un CV.')
            return
        revision = profile.get('class_revision')
        options = class_offer(key, revision, current, user_id=ctx.author.id)

        async def redeem(name):
            if name not in options and not (current and name == current):
                return False
            # Saldo, vigencia y nueva clase se confirman en una sola escritura.
            outcome = await asyncio.to_thread(
                self.signatures.update_one, {'_id': key, 'cv': {'$gte': 1}, 'class_revision': revision},
                {'$inc': {'cv': -1, 'class_revision': 1}, '$set': {'class': name}})
            return outcome.modified_count == 1

        moves = '\n'.join(f'**{name}**: {", ".join(BATTLE_CLASSES[name])}' for name in options)
        hint = ' También cuesta 1 CV conservar tu clase actual.' if current else ''
        view = ClassPicker(ctx.author.id, options, current, redeem)
        view.message = await ctx.send(f'{summary}\n{moves}\nElige una opción para gastar **1 CV**.{hint}', view=view)

    async def assign_class(self, ctx, option):
        if ctx.guild is None or ctx.author.id != CLASS_ADMIN_ID:
            await ctx.send(f'Solo el administrador autorizado puede asignar clases. Usa `{ctx.prefix}clase` con un CV.')
            return
        target_arg, _, class_arg = option.strip().partition(' ')
        mention = USER_MENTION.fullmatch(target_arg)
        target = ctx.guild.get_member(int(mention[1])) if mention else None
        allowed = available_classes(target.id if target else None)
        name = next((n for n in allowed if n.casefold() == class_arg.strip().casefold()), None)
        if not target or is_bot(target) or not name:
            await ctx.send(f'Usa `{ctx.prefix}clase @usuario Huaso` con una cuenta humana. '
                           f'Clases: {", ".join(allowed)}.')
            return
        key = signature_key(battle_scope(ctx), target.id)
        await asyncio.to_thread(self.signatures.update_one, {'_id': key},
                                {'$set': {'class': name}, '$inc': {'class_revision': 1}}, upsert=True)
        await ctx.send(f'{display_text(target.display_name)} ahora pelea como **{name}**.')

    @discord.app_commands.command(name='nivel', description='Consulta tu nivel o el de otro jugador.')
    async def slash_nivel(self, interaction, jugador: discord.Member = None):
        ctx = await commands.Context.from_interaction(interaction)
        await self.nivel(ctx, *([jugador] if jugador else []))

    @discord.app_commands.command(name='logros', description='Consulta tus logros o los de otro jugador.')
    async def slash_logros(self, interaction, jugador: discord.Member = None):
        ctx = await commands.Context.from_interaction(interaction)
        await self.logros(ctx, jugador=jugador)

    @discord.app_commands.command(name='winrate', description='Consulta el porcentaje de victorias de una cuenta o personaje.')
    async def slash_winrate(self, interaction, jugador: discord.Member = None, personaje: str = None):
        ctx = await commands.Context.from_interaction(interaction)
        if jugador and personaje:
            await ctx.send('Elige un jugador o un personaje, solo uno.')
            return
        target = jugador or personaje
        await self.winrate(ctx, *([target] if target else []))

    @commands.command()
    async def logros(self, ctx, *, jugador=""):
        """Consulta tus logros o los de otro miembro del servidor."""
        member = ctx.author
        if isinstance(jugador, discord.Member):
            member = jugador
        elif jugador:
            mention = USER_MENTION.fullmatch(jugador.strip())
            member = next((m for m in ctx.message.mentions if mention and m.id == int(mention[1])), None)
            if member is None:
                await ctx.send(f'Usa `{ctx.prefix}logros` o menciona a un usuario.')
                return
        if is_bot(member):
            await ctx.send('Los bots no coleccionan títulos.')
            return
        try:
            earned = await asyncio.to_thread(unlocked, self.history, battle_scope(ctx), f'user:{member.id}')
        except PyMongoError:
            await ctx.send('No pude consultar los logros. Intenta de nuevo más tarde.')
            return
        lines = [f'{"🏅" if name in earned else "🔒"} **{name}** · {goal}' for name, goal in HONORS.items()]
        embed = discord.Embed(title=f'Logros de {display_text(member.display_name)} · {len(earned)}/{len(HONORS)}',
                              description='\n'.join(lines))
        embed.set_footer(text=f'Usa {ctx.prefix}titulo equipar <nombre> para mostrarlo en la arena.')
        await ctx.send(embed=embed)

    @commands.hybrid_command()
    async def titulo(self, ctx, *, opcion=''):
        """Consulta, equipa o quita un título de Death Battle."""
        scope = battle_scope(ctx)
        key = signature_key(scope, ctx.author.id)
        option = ' '.join(opcion.casefold().split())
        try:
            if not option:
                profile = await asyncio.to_thread(self.signatures.find_one, {'_id': key}) or {}
                title = profile.get('battle_title') or 'ninguno'
                await ctx.send(f'Título equipado: {title}. Consulta `{ctx.prefix}logros` o usa '
                               f'`{ctx.prefix}titulo quitar`.')
                return
            title = None
            if option != 'quitar':
                title = next((name for name in HONORS if option == 'equipar ' + name.casefold()), None)
                if not title:
                    await ctx.send(f'Usa `{ctx.prefix}titulo equipar <nombre>`. Ver títulos en `{ctx.prefix}logros`.')
                    return
                earned = await asyncio.to_thread(unlocked, self.history, scope, f'user:{ctx.author.id}')
                if title not in earned:
                    await ctx.send(f'🔒 {title} · {HONORS[title]}')
                    return
            await asyncio.to_thread(self.signatures.update_one, {'_id': key},
                                    {'$set': {'battle_title': title}}, upsert=True)
        except PyMongoError:
            await ctx.send('No pude confirmar el título. Intenta de nuevo más tarde.')
            return
        await ctx.send(f'🏅 Título equipado: {title}' if title else 'Título retirado.')

    @commands.hybrid_command()
    @commands.guild_only()
    @commands.has_role('admin')
    @discord.app_commands.default_permissions(administrator=True)
    async def buff(self, ctx, jugador: discord.Member = None):
        """Favorece a un jugador en su próxima pelea. Elige a alguien o déjalo al azar."""
        await self.set_effect(ctx, jugador, nerf=False)

    @commands.hybrid_command()
    @commands.guild_only()
    @commands.has_role('admin')
    @discord.app_commands.default_permissions(administrator=True)
    async def nerfear(self, ctx, jugador: discord.Member = None):
        """Debilita a un jugador en su próxima pelea. Elige a alguien o déjalo al azar."""
        await self.set_effect(ctx, jugador, nerf=True)

    async def set_effect(self, ctx, jugador, *, nerf):
        if jugador is None:
            candidates = [m for m in ctx.guild.members if not is_bot(m)]
            if not candidates:
                await ctx.send('No hay jugadores disponibles.')
                return
            jugador = secrets.choice(candidates)
        if is_bot(jugador):
            await ctx.send('Solo puedes elegir a jugadores humanos.')
            return
        try:
            granted = await asyncio.to_thread(
                grant_buff, self.signatures, battle_scope(ctx), jugador.id, nerf=nerf)
        except PyMongoError:
            logger.exception('Error al guardar el efecto de combate')
            await ctx.send('No pude guardar el efecto.')
            return
        name = display_text(jugador.display_name)
        if nerf:
            await ctx.send(f'🔻 {name} ha sido nerfeado.'
                           if granted else f'{name} ya tiene un nerfeo pendiente.')
        else:
            await ctx.send(f'✨ {name} ha sido favorecido.'
                           if granted else f'{name} ya tiene un bufo pendiente.')

    async def consume_effects(self, profiles):
        active = {}
        for i, profile in profiles.items():
            effect = 'nerf' if profile.get('nerf') else 'buff'
            if profile.get(effect):
                # Solo una pelea puede reclamar el efecto, incluso en canales distintos.
                result = await asyncio.to_thread(
                    self.signatures.update_one, {'_id': profile['_id'], effect: True},
                    {'$unset': {effect: ''}})
                if result.modified_count:
                    active[i] = effect
        return active

    async def fight_profiles(self, scope, members):
        keys = {i: signature_key(scope, m.id) for i, m in enumerate(members)
                if m is not None and not is_bot(m)}
        if not keys:
            return {}
        query = {'_id': {'$in': list(keys.values())}}
        try:
            profiles = await asyncio.to_thread(
                lambda: {p['_id']: p for p in self.signatures.find(query)})
        except PyMongoError:
            logger.exception('Error al consultar movimientos; la pelea continúa sin ellos')
            return {}
        return {i: profiles[key] for i, key in keys.items() if key in profiles}

    @commands.hybrid_command(name='pelea', aliases=['deathbattle', 'battle'], usage='@usuario o <personaje> [segundo rival]')
    @commands.max_concurrency(1, per=commands.BucketType.channel, wait=False)
    @discord.app_commands.describe(
        p1='Menciona a un usuario o escribe <personaje>.',
        p2='Segundo rival. Déjalo vacío para luchar contra p1.')
    async def battle(self, ctx, *, p1: str, p2: str = None):
        """Desafía a un rival o enfrenta a dos."""
        if ctx.interaction:
            tokens = [p1.strip()]
            if p2 and p2.strip():
                tokens.append(p2.strip())
            if not all(re.fullmatch(r'<[^<>]+>', token) for token in tokens):
                await ctx.send('Escribe un solo @usuario o <personaje> por campo.')
                return
            mentions = [member for token in tokens if (match := USER_MENTION.fullmatch(token))
                        if (member := ctx.guild.get_member(int(match[1]))) is not None]
        else:
            # Con prefijo, discord.py entrega el resto del mensaje en p1.
            match = re.fullmatch(r'(<[^<>]+>)(?:\s+(<[^<>]+>))?', p1.strip())
            if not match:
                await ctx.send(usage(ctx))
                return
            tokens = [token for token in match.groups() if token]
            mentions = ctx.message.mentions
        try:
            fighters = [resolve_battle_rival(token, mentions) for token in tokens]
        except ValueError as error:
            await ctx.send(str(error))
            return

        if len(fighters) == 1:
            fighters.insert(0, (ctx.author.display_name, ctx.author))

        names, members = zip(*fighters)
        if all(members) and members[0].id == members[1].id:
            await ctx.send('Elige dos rivales distintos.')
            return
        if names[0].casefold() == names[1].casefold():
            if not all(members):
                await ctx.send('Elige dos rivales con nombres distintos.')
                return
            names = tuple(m.name for m in members)

        await self._fight(ctx, fighters, names=names, challenger_id=ctx.author.id)

    async def _fight(self, ctx, fighters, *, names, challenger_id, original_winner=None, consented=False):
        scope = battle_scope(ctx)
        members = [m for _, m in fighters]
        keys = {(scope, m.id) for m in members if m is not None and not is_bot(m)}
        if keys & self._fighters_busy:
            await ctx.send('Uno de los jugadores ya está peleando en este servidor.')
            return
        self._fighters_busy.update(keys)
        reservation = None
        try:
            if consented:
                ids = [m.id for m in members]
                profile_keys = [signature_key(scope, i) for i in ids]
                duel_id = ctx.message.id
                gear = await asyncio.to_thread(self.equipment.reserve, profile_keys, duel_id)
                # El loot exige cuentas que lleven al menos una semana en el servidor.
                cutoff = datetime.now(timezone.utc) - timedelta(days=7)
                eligible = all(m.joined_at is not None and m.joined_at <= cutoff for m in members)
                reservation = (profile_keys, ids, duel_id, gear, eligible)
            await self._run_fight(ctx, fighters, names=names, challenger_id=challenger_id,
                                  original_winner=original_winner, reservation=reservation)
        except GearBusy as exc:
            await ctx.send(str(exc))
        except PyMongoError:
            if not consented:
                raise
            logger.exception('No pude confirmar el duelo con equipamiento')
            await ctx.send('No pude confirmar el duelo con equipo.')
        finally:
            try:
                if reservation is not None:
                    await asyncio.to_thread(self.equipment.release, reservation[0], reservation[2])
            except PyMongoError:
                logger.exception('No pude liberar la reserva de equipo; expirará automáticamente')
            finally:
                self._fighters_busy.difference_update(keys)

    async def _run_fight(self, ctx, fighters, *, names, challenger_id, original_winner=None, reservation=None):
        """Ejecuta una pelea completa por turnos y registra el resultado.

        Sólo el combate original ofrece revancha. El comando se registra con
        el id del mensaje que lo invocó y la revancha con el de su cartelera.
        `names` son las etiquetas ya desambiguadas por el comando (cuentas con
        el mismo apodo se muestran por su usuario); las revanchas las heredan.
        La elegibilidad de XP se evalúa siempre con el autor del comando
        original, nunca con quien pulsa Revancha.
        """
        members = [member for _, member in fighters]
        avatars = await asyncio.gather(*(read_avatar(m) for m in members))
        card = await asyncio.to_thread(render_battle_card, names, avatars)
        labels = tuple(display_text(n) for n in names)
        profiles = await self.fight_profiles(battle_scope(ctx), members)
        classes = {i: name for i, p in profiles.items() if (name := equipped_class(members[i].id, p.get('class')))}
        signatures = {i: display_text(secrets.choice(p['moves'])) for i, p in profiles.items()
                      if p.get('moves') and classes.get(i) != AKATSUKI_CLASS}
        board_labels = tuple(f'{label} · {classes[i]}' if i in classes else label for i, label in enumerate(labels))
        board_labels = tuple(f"{label} · 🏅 {profiles[i]['battle_title']}"
                             if profiles.get(i, {}).get('battle_title') in HONORS else label
                             for i, label in enumerate(board_labels))
        active = await self.consume_effects(profiles) if reservation is not None else {}
        gear = {i: item for i, item in reservation[3].items() if item} if reservation and not active else {}
        maximum = starting_hp(gear)
        if gear:
            board_labels = tuple(f'{label} · {ITEMS[gear[i]].name}' if i in gear else label
                                 for i, label in enumerate(board_labels))
        introduction = '¡Los dos rivales entran a la arena!'
        if reservation and active:
            introduction += ' El buff/nerfeo desactiva todo el equipo.'
        embed = scoreboard(board_labels, maximum, '⚔️ Death Battle', introduction, maximum)
        with card:
            poster = discord.File(card, filename='deathbattle.png')
            message = await ctx.send(embed=embed, file=poster, allowed_mentions=discord.AllowedMentions.none())
        record_id = message.id if original_winner is not None else ctx.message.id

        if reservation is None:
            active = await self.consume_effects(profiles)
        turns = battle_with_effects(active) if active else list(simulate_battle(gear=gear) if gear else simulate_battle())
        markers = {'buff': ' · ✨', 'nerf': ' · 🔻'}
        board_labels = tuple(label + markers.get(active.get(i), '')
                             for i, label in enumerate(board_labels))
        first_hit = set(classes)
        log_lines = [f'{board_labels[0]} vs. {board_labels[1]} · PV iniciales: {maximum[0]} – {maximum[1]}']
        for number, turn in enumerate(turns, 1):
            await asyncio.sleep(2)
            attacker_class = classes.get(turn.attacker)
            exclusive = attacker_class == AKATSUKI_CLASS or (turn.damage > 0 and turn.attacker in first_hit)
            text = turn.narrate(labels, BATTLE_CLASSES.get(attacker_class, ()), exclusive=exclusive)
            if turn.damage:
                first_hit.discard(turn.attacker)
            if turn.damage and turn.attacker in signatures:
                move = signatures.pop(turn.attacker)
                text = f'✨ {labels[turn.attacker]} usa **{move}**. {text}'
            log_lines.append(f'Turno {number} · {text} · PV: {turn.hp[0]} – {turn.hp[1]}')
            if 0 in turn.hp or turn.defender_fled:
                ending = 'huida' if turn.defender_fled else 'KO'
                title = f'🏆 ¡Victoria de {labels[turn.attacker]} por {ending}!'
                embed = scoreboard(board_labels, turn.hp, title, f'Turno {number} · {text}', maximum)
                final_card = await asyncio.to_thread(render_battle_card, names, avatars, loser=1 - turn.attacker)
                combat_log = '\n'.join([*log_lines, title])
                if reservation is None and original_winner is None and any(m is not None and not is_bot(m) for m in members):
                    view = RematchView(self, ctx, fighters, names, combat_log, turn.attacker)
                    view.message = message
                else:
                    view = CombatLogView(combat_log)
                with final_card:
                    poster = discord.File(final_card, filename='deathbattle-final.png')
                    embed.set_image(url=f'attachment://{poster.filename}')
                    await message.edit(embed=embed, attachments=[poster], view=view)
                await self.record_result(ctx, message, embed, fighters, turn.attacker,
                                         record_id=record_id, names=names, challenger_id=challenger_id,
                                         winner_hp=turn.hp[turn.attacker],
                                         revenge=original_winner == 1 - turn.attacker,
                                         turns=number, fled=turn.defender_fled, combat_log=combat_log,
                                         reservation=reservation, gear=gear, winner_max_hp=maximum[turn.attacker])
                if turn.defender_fled:
                    try:
                        await message.add_reaction(random.choice(('😆', '😂', '🤣', '😹', '🐔')))
                    except discord.HTTPException:
                        logger.warning('No pude añadir la reacción de huida a la pelea %s', ctx.message.id)
                winner = members[turn.attacker]
                if ctx.guild is not None and winner is not None and winner.id in VICTORY_EMOJIS:
                    emoji_name = VICTORY_EMOJIS[winner.id]
                    emoji = discord.utils.get(ctx.guild.emojis, name=emoji_name)
                    if emoji is not None:
                        try:
                            await message.add_reaction(emoji)
                        except discord.HTTPException:
                            logger.warning('No pude añadir :%s: a la pelea %s', emoji_name, record_id)
                return
            await message.edit(embed=scoreboard(board_labels, turn.hp, f'⚔️ Turno {number}', text, maximum))

    async def record_result(self, ctx, message, embed, fighters, winner, *,
                            record_id, names, turns, fled, challenger_id, combat_log, winner_hp, revenge,
                            reservation=None, gear=None, winner_max_hp=MAX_HP):
        members = [member for _, member in fighters]
        eligible = (all(members) and not any(is_bot(m) for m in members)
                    and members[0].id != members[1].id
                    and ctx.author.id in (member.id for member in members))
        participants = [{'key': fighter_key(name, member), 'name': label}
                        for (name, member), label in zip(fighters, names)]
        result = {
            'scope': battle_scope(ctx),
            'finished_at': datetime.now(timezone.utc),
            'winner': participants[winner],
            'loser': participants[1 - winner],
            'final': 'huida' if fled else 'ko',
            'turns': turns,
            'winner_hp': winner_hp,
            'revenge': revenge,
            'poster_id': message.id,
            'combat_log': combat_log,
        }
        if eligible:
            result['xp_day'] = result['finished_at'].strftime('%Y-%m-%d')
        reward = cv_news = title_news = None
        gear_news = {}
        if reservation:
            result.update({'equipment': {participants[i]['key']: item for i, item in gear.items()},
                           'equipment_version': BALANCE_VERSION, 'winner_max_hp': winner_max_hp,
                           'consented': True})
        try:
            async with self._result_locks[result['scope']]:
                if reservation:
                    inserted, gear_news = await asyncio.to_thread(
                        self.equipment.finish, reservation[0], reservation[1], record_id, result,
                        gear, reservation[4])
                else:
                    outcome = await asyncio.to_thread(
                        self.history.update_one, {'_id': record_id},
                        {'$setOnInsert': result}, upsert=True)
                    inserted = outcome.upserted_id is not None
                if inserted:
                    if eligible:
                        reward = await self.reward_text(ctx, result)
                    cv_news = await self.award_cv_drop(ctx, result, members[winner])
                    if ctx.guild is not None and reservation is None:
                        try:
                            title_news = await self.resolve_title(
                                ctx.guild, members[winner], members[1 - winner],
                                challenger_id if eligible else None, record_id)
                        except PyMongoError:
                            logger.exception('No pude resolver el título de la pelea %s', record_id)
                            title_news = 'El combate quedó registrado, pero no pude confirmar el título.'
        except PyMongoError:
            logger.exception('Error al guardar la pelea %s', record_id)
            await ctx.send('Terminó la pelea, pero no pude confirmar que se guardara el resultado.')
            return
        # Marcador histórico cara a cara del scope; sin datos confirmados no
        # se muestra nada (nunca se inventa el marcador).
        head_to_head = await self.head_to_head_text(result['scope'], participants)
        lines = [embed.description]
        if head_to_head is not None:
            lines.append(head_to_head)
        if revenge:
            lines.append(f"⚔️ ¡Venganza de {display_text(result['winner']['name'])}!")
        if winner_hp == 1:
            lines.append('💓 ¡Victoria agónica con 1 PV!')
        elif winner_hp == winner_max_hp:
            lines.append('💎 ¡Intocable! Victoria sin recibir daño.')
        if reward is not None:
            lines.append(reward)
        if cv_news is not None:
            lines.append(cv_news)
        if title_news:
            lines.append(title_news)
        for i, notices in gear_news.items():
            lines.extend(f'{display_text(names[i])}: {notice}' for notice in notices)
        if len(lines) == 1:
            return
        embed.description = '\n'.join(lines)
        try:
            await message.edit(embed=embed)
        except discord.HTTPException:
            logger.warning('No pude anunciar la XP de la pelea %s', record_id)

    def cv_drop_roll(self):
        """Tirada independiente del 5 % para el Currículum Vitae del ganador."""
        return secrets.randbelow(100) < 5

    async def award_cv_drop(self, ctx, result, winner_member):
        """Añade un 📄 Currículum Vitae al inventario del ganador humano de
        una victoria recién registrada (5 %; cualquier modalidad: PVE,
        exhibición, revancha o DM).

        Devuelve el anuncio para la cartelera, o None si no hay premio
        (tirada fallida, ganador bot o personaje) o si la escritura falla;
        en ese caso el error queda aislado y no afecta a las demás recompensas.
        """
        if winner_member is None or is_bot(winner_member) or not self.cv_drop_roll():
            return None
        key = signature_key(result['scope'], winner_member.id)
        try:
            await asyncio.to_thread(
                self.signatures.update_one, {'_id': key}, {'$inc': {'cv': 1}}, upsert=True)
        except PyMongoError:
            logger.exception('No pude registrar el Currículum Vitae de %s', key)
            return None
        name = display_text(result['winner']['name'])
        return (f'📄 Currículum Vitae añadido al inventario de {name}. '
                f'Úsalo con `{ctx.prefix}clase`.')

    async def head_to_head_text(self, scope, participants):
        """Texto del marcador histórico entre ambos rivales, o None si el
        historial no se puede consultar (no se inventa el marcador)."""
        first, second = participants
        try:
            wins_first, wins_second = await asyncio.gather(*(
                asyncio.to_thread(self.history.count_documents,
                                  {'scope': scope, 'winner.key': winner, 'loser.key': loser})
                for winner, loser in ((first['key'], second['key']),
                                      (second['key'], first['key']))))
        except PyMongoError:
            logger.exception('Error al consultar el historial cara a cara')
            return None
        score = (f'Historial cara a cara: {display_text(first["name"])} {wins_first} '
                f'– {wins_second} {display_text(second["name"])}')

        if wins_first + wins_second >= 2:
            try:
                leader, lines = await asyncio.to_thread(
                    rivalry, self.history, scope, first['key'], second['key'], wins_first + wins_second)
                name = first['name'] if leader == first['key'] else second['name']
                score = '\n'.join([score, *(line.format(name=display_text(name)) for line in lines)])
            except PyMongoError:
                logger.exception('No pude consultar la racha entre rivales')
        return score

    async def reward_text(self, ctx, result):
        """Calcula el texto de recompensa de una victoria recién insertada.

        Devuelve None si no hay nada que anunciar (error de Mongo, grupo
        ausente o sin cambios de XP). El lock lo sostiene quien llama.
        """
        pipeline = xp_projection(result['scope'], result['winner']['key'])
        try:
            rows = await asyncio.to_thread(lambda: list(self.history.aggregate(pipeline)))
            winner_id = int(result['winner']['key'].split(':')[1])
            bonus = await self.equipment_xp(result['scope'], winner_id)
        except PyMongoError:
            logger.exception('Error al proyectar la XP de la pelea %s', ctx.message.id)
            return None  # El resultado quedó guardado, pero no se anuncia XP sin confirmarla.
        group = (result['loser']['key'], result['xp_day'])
        count = next((row['wins'] for row in rows
                      if (row['_id']['loser'], row['_id']['day']) == group), 0)
        if count == 0:
            return None
        # Quita virtualmente esta victoria del grupo para calcular la XP anterior.
        raw_after = projected_xp(rows) + bonus
        raw_before = raw_after - (WIN_XP if 1 <= count <= DAILY_WINS else 0)
        before = progress(raw_before)  # progress ya satura en MAX_XP.
        after = progress(raw_after)
        lines = []
        if after.xp > before.xp:
            lines.append(f'+{after.xp - before.xp} XP')
            if after.level > before.level:
                lines.append(f'¡Nivel {after.level}: {after.title}!')
                if before.level < SECOND_SIGNATURE_LEVEL <= after.level:
                    lines.append(f'¡Desbloqueaste tu segundo movimiento! Usa `{ctx.prefix}personalizar`.')
            if after.next_cost is None:
                lines.append('Inmortal · Nivel máximo')
            else:
                lines.append(f'{after.in_level}/{after.in_level + after.next_cost} XP '
                             f'para el nivel {after.level + 1}.')
        elif count > DAILY_WINS:
            lines.append(f'Esta victoria no da XP: ya superaste el límite de {DAILY_WINS} '
                         f'victorias contra {display_text(result["loser"]["name"])} '
                         f'hoy (día UTC {result["xp_day"]}).')
        else:
            lines.append('Nivel máximo: esta victoria no da más XP.')
        return ' · '.join(lines)

    @commands.command(aliases=['lvl'], usage='[@usuario]')
    async def nivel(self, ctx, *jugador: str):
        """Muestra tu nivel de Death Battle; con mención, el de otra cuenta."""
        if len(jugador) > 1:
            await ctx.send(nivel_usage(ctx))
            return
        if jugador:
            try:
                _, member = resolve_fighter(jugador[0], ctx.message.mentions)
            except ValueError as error:
                await ctx.send(str(error))
                return
            if member is None:
                await ctx.send('El nivel solo se consulta para cuentas de usuario. '
                               f'Menciona a alguien con @. {nivel_usage(ctx)}')
                return
            if is_bot(member):
                await ctx.send('El nivel solo se consulta para cuentas humanas, no para bots.')
                return
        else:
            member = ctx.author
        scope = battle_scope(ctx)
        try:
            estado = await self.player_progress(scope, member.id)
        except PyMongoError:
            logger.exception('Error al consultar la XP de Death Battle')
            await ctx.send('No pude consultar el historial. Intenta de nuevo más tarde.')
            return
        try:
            key = signature_key(scope, member.id)
            profile = await asyncio.to_thread(self.signatures.find_one, {'_id': key})
            class_label = equipped_class(member.id, (profile or {}).get('class')) or 'Sin clase'
        except PyMongoError:
            logger.exception('No pude consultar la clase de %s', member.id)
            class_label = 'No disponible'
        champion = None
        if ctx.guild is not None:
            # La tarjeta solo lee al titular; no cubre vacantes ni modifica roles.
            try:
                champion = await asyncio.to_thread(self.champions.find_one, {'_id': ctx.guild.id})
            except PyMongoError:
                logger.exception('No pude verificar la insignia de campeón en %s', ctx.guild.id)
        embed = level_embed(member, estado, class_label=class_label,
                            is_champion=champion is not None and champion['user_id'] == member.id)
        await ctx.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    @commands.command(usage='[@usuario o "personaje"]')
    async def winrate(self, ctx, *jugador: str):
        """Muestra el porcentaje de victorias en Death Battle; sin argumentos, consulta tu cuenta."""
        if len(jugador) > 1:
            await ctx.send(winrate_usage(ctx))
            return
        if jugador:
            try:
                name, member = resolve_fighter(jugador[0], ctx.message.mentions)
            except ValueError as error:
                await ctx.send(str(error))
                return
        else:
            name, member = ctx.author.display_name, ctx.author
        scope = battle_scope(ctx)
        key = fighter_key(name, member)
        try:
            wins, losses = await asyncio.gather(*(
                asyncio.to_thread(self.history.count_documents, {'scope': scope, f'{side}.key': key})
                for side in ('winner', 'loser')
            ))
        except PyMongoError:
            logger.exception('Error al consultar el historial de Death Battle')
            await ctx.send('No pude consultar el historial. Intenta de nuevo más tarde.')
            return

        total = wins + losses
        if total:
            text = (f'{display_text(name)}: {100 * wins / total:.1f}% de victorias '
                    f'(victorias: {wins}, derrotas: {losses}).')
        else:
            text = f'{display_text(name)} no tiene peleas registradas aquí.'
        await ctx.send(text, allowed_mentions=discord.AllowedMentions.none())

    async def ranking_rows(self, scope, *, exclude=None, official=False):
        match = {'scope': scope}
        if exclude is not None:
            match['_id'] = {'$ne': exclude}
        if official:
            match['consented'] = {'$ne': True}
        pipeline = [
            {'$match': match},
            {'$group': {'_id': '$winner.key',
                        'wins': {'$sum': 1},
                        'name': {'$first': '$winner.name'}}},
            {'$sort': {'wins': -1, '_id': 1}},
        ]

        return await asyncio.to_thread(lambda: list(self.history.aggregate(pipeline)))

    @staticmethod
    def champion_seconds(state, now):
        """Suma el reinado en curso sin modificar los totales ya cerrados."""
        totals = dict(state.get('champion_seconds', {}))
        start = state.get('crowned_at') or state.get('tracked_since')
        if start:
            if start.tzinfo is None:
                start = start.replace(tzinfo=timezone.utc)
            key = str(state['user_id'])
            totals[key] = totals.get(key, 0) + max(0, (now - start).total_seconds())
        return totals

    async def set_champion(self, guild, member, *, streak=None):
        """Registra al campeón con la marca de su coronación y reinicia
        cualquier racha de retador heredada del titular anterior."""
        state = await asyncio.to_thread(self.champions.find_one, {'_id': guild.id})
        now = datetime.now(timezone.utc)
        await asyncio.to_thread(
            self.champions.update_one, {'_id': guild.id},
            {'$set': {'user_id': member.id,
                      'crowned_at': now,
                      'champion_seconds': self.champion_seconds(state or {}, now),
                      'streak': streak}},
            upsert=True)

    async def _save_streak(self, guild, streak):
        """Persiste la racha del retador sin tocar la titularidad."""
        await asyncio.to_thread(self.champions.update_one, {'_id': guild.id},
                                {'$set': {'streak': streak}}, upsert=True)

    def _protection_left(self, state):
        """Tiempo de protección restante del titular, o None si no aplica.

        Los titulares sin marca de coronación (datos antiguos) se prefieren
        sin cooldown: siguen exigiendo dos victorias para ser destronados.
        """
        crowned_at = (state or {}).get('crowned_at')
        if not crowned_at:
            return None
        if crowned_at.tzinfo is None:  # Fechas antiguas o ingenuas: asumimos UTC.
            crowned_at = crowned_at.replace(tzinfo=timezone.utc)
        return CHAMPION_PROTECTION - (datetime.now(timezone.utc) - crowned_at)

    async def current_champion(self, guild, rows=None, *, exclude=None):
        """Con el lock del servidor: conserva al titular o cubre un título vacante."""
        state = await asyncio.to_thread(self.champions.find_one, {'_id': guild.id})
        if state:
            member = guild.get_member(state['user_id'])
            if member is not None and not is_bot(member):
                return member
        # El ranking general incluye duelos con equipo; la corona vacante no.
        rows = await self.ranking_rows(f'guild:{guild.id}', exclude=exclude, official=True)
        for row in rows:
            if row['_id'].startswith('user:'):
                member = guild.get_member(int(row['_id'][5:]))
                if member is not None and not is_bot(member):
                    await self.set_champion(guild, member)
                    return member
        return None

    async def resolve_title(self, guild, victor, rival, challenger_id, record_id):
        """Resuelve el título tras cada pelea registrada del servidor.

        Un título vacante lo toma el primer ganador humano. Con titular, el
        campeón queda protegido una hora desde su coronación (durante ella
        no se acumulan rachas en su contra) y después un retador necesita
        dos desafíos elegibles consecutivos ganados para destronarlo; la
        revancha cuenta como segundo desafío si la inicia el propio
        retador. Las exhibiciones y duelos ajenos no cuentan.
        """
        # Si hay que inaugurar el campeonato, primero cuenta el ranking anterior al duelo.
        previous = await self.current_champion(guild, exclude=record_id)
        state = await asyncio.to_thread(self.champions.find_one, {'_id': guild.id})
        champion = previous
        news = None
        if victor is not None:
            victor = guild.get_member(victor.id)
        if victor is not None and not is_bot(victor):
            if champion is None:
                champion = victor
                await self.set_champion(guild, champion)
                news = f'👑 ¡{display_text(champion.display_name)} es el nuevo campeón chileno!'
            elif victor.id == champion.id:
                news = await self._champion_defense(guild, state, champion, rival, challenger_id)
            elif challenger_id == victor.id and rival is not None and rival.id == champion.id:
                news, champion = await self._challenge_progress(guild, state, champion, victor)
        if champion is None:
            return None
        warning = await self.sync_champion_role(guild, champion, previous)
        return '\n'.join(filter(None, (news, warning)))

    async def _champion_defense(self, guild, state, champion, rival, challenger_id):
        """El campeón retuvo: sólo rompe la racha si el retador inició
        el desafío y perdió (challenger_id == rival.id). Si la campeona
        inicia y gana, no cuenta para el campeonato. Las exhibiciones
        tampoco rompen nada. Devuelve None si no hay racha que romper.
        """
        streak = (state or {}).get('streak')
        if challenger_id is None or rival is None or not streak:
            return None
        if challenger_id != rival.id or streak.get('challenger_id') != rival.id:
            return None
        await self._save_streak(guild, None)
        return (f'🛡️ {display_text(champion.display_name)} retiene el título: '
                f'{display_text(rival.display_name)} pierde su racha de retador.')

    async def _challenge_progress(self, guild, state, champion, victor):
        """Cuenta una victoria elegible del retador contra el campeón.

        Durante la protección no se acumula. La racha es del último
        retador que venció: una victoria de otro la sustituye. Devuelve
        la noticia y el campeón vigente tras la pelea.
        """
        left = self._protection_left(state)
        if left is not None and left > timedelta(0):
            minutes = max(1, math.ceil(left.total_seconds() / 60))
            return (f'🛡️ {display_text(champion.display_name)} está protegido: la victoria '
                    f'de {display_text(victor.display_name)} no cuenta para la corona todavía; '
                    f'podrá destronarlo en unos {minutes} minutos.', champion)
        streak = (state or {}).get('streak')
        if streak and streak.get('challenger_id') == victor.id:
            wins = streak.get('wins', 0) + 1
        else:
            wins = 1
        if wins >= TITLE_DEFENSES:
            await self.set_champion(guild, victor)
            return (f'👑 ¡{display_text(victor.display_name)} destrona a '
                    f'{display_text(champion.display_name)} y es el nuevo campeón chileno!',
                    victor)
        await self._save_streak(guild, {'challenger_id': victor.id, 'wins': wins})
        return (f'⚔️ {display_text(victor.display_name)} vence al campeón: victoria '
                f'{wins} de {TITLE_DEFENSES}. Una más y le quita el título a '
                f'{display_text(champion.display_name)}.', champion)

    async def sync_champion_role(self, guild, champion, previous=None):
        try:
            role = discord.utils.get(guild.roles, name=CHAMPION_ROLE)
            if role is None:  # Puede existir antes de que llegue el evento de creación a la caché.
                role = discord.utils.get(await guild.fetch_roles(), name=CHAMPION_ROLE)
            if role is None:
                role = await guild.create_role(name=CHAMPION_ROLE, reason='Campeonato de Death Battle')
            holders = {member.id: member for member in role.members}
            transfer = previous is not None and previous.id != champion.id
            if transfer or champion.id not in holders:
                await champion.add_roles(role, reason='Campeón vigente de Death Battle')
            # El evento de Discord que actualiza la caché puede llegar después del duelo.
            if transfer:
                holders[previous.id] = previous
            for member in holders.values():
                if member.id != champion.id:
                    await member.remove_roles(role, reason='Cambio de campeón de Death Battle')
        except discord.HTTPException:
            logger.exception('No pude sincronizar el rol de campeón en %s', guild.id)
            return ('No pude actualizar el rol de campeón. Revisa el permiso «Gestionar roles» '
                    'y la posición del rol del bot; vuelve a consultar el ranking para reintentar.')

    async def visible_in_ranking(self, ctx, key):
        if not key.startswith('user:'):
            return False  # Los personajes conservan su historial, no un puesto en el ranking.
        user_id = int(key[5:])
        if user_id == ctx.bot.user.id:
            return False
        member = ctx.guild.get_member(user_id) if ctx.guild else None
        user = member or ctx.bot.get_user(user_id)
        if user is None:
            try:
                user = await ctx.bot.fetch_user(user_id)
            except discord.NotFound:
                return False
        return not is_bot(user)

    @commands.hybrid_command(aliases=['toppeleas'])
    async def top(self, ctx):
        """Muestra el ranking de victorias de cuentas humanas de Discord."""
        scope = battle_scope(ctx)
        warning = None
        champion = None
        totals = {}
        try:
            async with self._result_locks[scope]:
                rows = await self.ranking_rows(scope)
                if rows and ctx.guild is not None:
                    champion = await self.current_champion(ctx.guild, rows)
                    if champion is not None:
                        state = await asyncio.to_thread(self.champions.find_one, {'_id': ctx.guild.id})
                        now = datetime.now(timezone.utc)
                        if not state.get('crowned_at') and not state.get('tracked_since'):
                            # El primer ranking inicia el contador antiguo sin renovar la protección.
                            await asyncio.to_thread(self.champions.update_one, {'_id': ctx.guild.id},
                                                    {'$set': {'tracked_since': now}})
                        totals = self.champion_seconds(state, now)
                        rows.sort(key=lambda row: row['_id'] != f'user:{champion.id}')
                        warning = await self.sync_champion_role(ctx.guild, champion)
        except PyMongoError:
            logger.exception('Error al consultar el ranking de Death Battle')
            await ctx.send('No pude consultar el historial. Intenta de nuevo más tarde.')
            return

        if not rows:
            await ctx.send('Todavía no hay peleas registradas aquí.')
            return

        try:
            rows = [row for row in rows if await self.visible_in_ranking(ctx, row['_id'])]
        except discord.HTTPException:
            await ctx.send('No pude verificar las cuentas del ranking. Intenta de nuevo más tarde.')
            return
        if not rows:
            await ctx.send('No hay participantes que mostrar en el ranking.')
            return

        lines = []
        crowned_key = f'user:{champion.id}' if champion else None
        for position, row in enumerate(rows, 1):
            noun = 'victoria' if row['wins'] == 1 else 'victorias'
            leader = position == 1 if ctx.guild is None else row['_id'] == crowned_key
            badge = '👑' if leader else '🔴'
            line = f'{badge} {display_text(row["name"])}: {row["wins"]} {noun}'
            if champion is not None:
                seconds = totals.get(row['_id'].removeprefix('user:'), 0)
                hours = round(seconds / 3600, 2)
                if hours > 0:
                    line += f' · {hours:.2f} h de campeón'
            lines.append(line)
        title = 'Campeonato · Death Battle' if ctx.guild is not None else 'Ranking de victorias · Death Battle'
        await send_ranking(ctx, title, lines)
        if warning:
            await ctx.send(warning)

    @winrate.error
    async def winrate_error(self, ctx, error):
        if isinstance(error, commands.ArgumentParsingError):
            await ctx.send(winrate_usage(ctx))
        else:
            raise error

    @nivel.error
    async def nivel_error(self, ctx, error):
        if isinstance(error, commands.ArgumentParsingError):
            await ctx.send(nivel_usage(ctx))
        else:
            raise error

    @battle.error
    async def battle_error(self, ctx, error):
        if isinstance(error, commands.MaxConcurrencyReached):
            await ctx.send('Ya hay un combate en este canal. Espera a que termine para iniciar otro.')
        elif isinstance(error, (commands.ArgumentParsingError, commands.MissingRequiredArgument)):
            await ctx.send(usage(ctx))
        else:
            raise error


async def setup(bot):
    cog = DeathBattle(bot.deathbattle_history, bot.deathbattle_signatures, bot.deathbattle_champions,
                      getattr(bot, "deathbattle_equipment", None))
    await bot.add_cog(cog)
    bot.add_view(cog.persistent_log)
