"""Native Discord controls for choosing a class."""

import asyncio
import logging

import discord
from pymongo.errors import PyMongoError

logger = logging.getLogger(__name__)
CLASS_PICKER_TIMEOUT = 180

class ClassPicker(discord.ui.View):
    """Let an owner redeem one of up to three class choices.

    ``redeem(class_name)`` atomically checks and redeems across all views,
    returning False when the choice has expired or already been used.
    """

    def __init__(self, owner_id, options, current, redeem):
        options = list(options)
        if any(not isinstance(name, str) for name in options):
            raise ValueError('options solo admite nombres de clase de tipo string.')
        options = list(dict.fromkeys(options))
        if len(options) != 3:
            raise ValueError('options debe contener exactamente 3 nombres de clase distintos.')
        if any(not name for name in options):
            raise ValueError('Los nombres de clase no pueden estar vacíos.')
        if current is not None and current in options:
            raise ValueError('current debe estar fuera de las opciones.')
        super().__init__(timeout=CLASS_PICKER_TIMEOUT)
        self.owner_id = owner_id
        self.current = current
        self.redeem = redeem
        self._lock = asyncio.Lock()
        self.message = None
        for name in options:
            self._add_class_button(name, name)
        if current is not None:
            self._add_class_button('Conservar clase actual', current, discord.ButtonStyle.secondary)

    def _add_class_button(self, label, class_name, style=discord.ButtonStyle.primary):
        button = discord.ui.Button(label=label, style=style)
        button.callback = lambda interaction, choice=class_name: self._choose(interaction, choice)
        self.add_item(button)

    async def interaction_check(self, interaction):
        if interaction.user.id != self.owner_id:
            await self._deny(interaction, 'Solo quien inició esta selección puede elegir una clase.')
            return False
        return True

    async def _choose(self, interaction, class_name):
        # interaction_check also runs in Discord dispatch; keep this guard for
        # direct callback invocation and tests.
        if interaction.user.id != self.owner_id:
            await self._deny(interaction, 'Solo quien inició esta selección puede elegir una clase.')
            return
        async with self._lock:
            if self.is_finished():
                await self._deny(interaction, 'Esta selección ya venció o fue utilizada.')
                return
            try:
                await interaction.response.defer(ephemeral=True, thinking=True)
            except discord.HTTPException:
                logger.warning('No pude diferir la selección de clase')
                return
            try:
                redeemed = await self.redeem(class_name)
            except PyMongoError:
                logger.exception('No se pudo canjear la clase %s', class_name)
                await self._finish()
                await self._followup(interaction, 'No se pudo guardar la selección. Inténtalo de nuevo.')
                return
            except Exception:
                logger.exception('Error inesperado al canjear la clase %s', class_name)
                await self._finish()
                await self._followup(interaction, 'No se pudo guardar la selección. Inténtalo de nuevo.')
                return
            if not redeemed:
                await self._finish()
                await self._followup(interaction, 'Esta selección ya venció o fue utilizada.')
                return
            await self._finish()
            await self._followup(interaction, f'¡Clase {class_name} confirmada!')

    async def on_timeout(self):
        # Expiration only removes the controls; it never calls redeem.
        await self._finish()

    async def _finish(self):
        self.stop()
        self.clear_items()
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                logger.warning('No pude retirar los botones de selección de clase')

    async def _deny(self, interaction, message):
        try:
            await interaction.response.send_message(message, ephemeral=True)
        except discord.HTTPException:
            logger.warning('No pude responder a la selección de clase')

    async def _followup(self, interaction, message):
        try:
            await interaction.followup.send(message, ephemeral=True)
        except discord.HTTPException:
            logger.warning('No pude enviar el resultado de selección de clase')
