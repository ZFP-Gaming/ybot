import logging

import discord
from pymongo.errors import PyMongoError

logger = logging.getLogger(__name__)

SIGNATURE_TIMEOUT = 300
MAX_SIGNATURE_LEN = 60


def clean_signature(raw):
    """Normaliza un movimiento: recorta espacios y valida longitud/saltos.

    Devuelve '' para entradas vacías (el segundo movimiento es borrable).
    Permite unicode, llaves y markdown: sólo recorta y controla saltos de
    línea y longitud.
    """
    name = (raw or '').strip()
    if not name:
        return ''
    if any(character in name for character in '\n\r\t'):
        raise ValueError('Un movimiento no puede contener saltos de línea.')
    if len(name) > MAX_SIGNATURE_LEN:
        raise ValueError(f'Un movimiento no puede pasar de {MAX_SIGNATURE_LEN} caracteres.')
    return name


class SignatureModal(discord.ui.Modal, title='Editar movimientos'):
    """Modal privado con uno o dos movimientos; el primero es obligatorio y
    el segundo opcional (vacío lo borra)."""

    def __init__(self, editor):
        super().__init__(timeout=SIGNATURE_TIMEOUT)
        self.editor = editor
        for index in range(editor.slots):
            required = index == 0
            default = editor.names[index] if index < len(editor.names) else ''
            label = ('Movimiento principal' if index == 0
                     else 'Movimiento secundario (vacío lo borra)')
            self.add_item(discord.ui.Label(
                text=label,
                component=discord.ui.TextInput(
                    default=default,
                    required=required,
                    max_length=MAX_SIGNATURE_LEN,
                    placeholder='Golpe Solar' if index == 0 else 'Patada Lunar',
                ),
            ))

    def _inputs(self):
        return [child.component for child in self.children
                if isinstance(child, discord.ui.Label)
                and isinstance(child.component, discord.ui.TextInput)]

    async def on_submit(self, interaction):
        # El dueño se comprueba también al enviar: el modal es privado, pero
        # no confiamos en que sólo él pueda llegar hasta aquí.
        if interaction.user.id != self.editor.owner_id:
            await self._deny(interaction,
                             'Sólo el dueño de esta firma puede guardar sus movimientos.')
            return
        try:
            movements = [clean_signature(text_input.value)
                         for text_input in self._inputs()]
        except ValueError as error:
            await self._deny(interaction, str(error))
            return
        if not movements[0]:
            await self._deny(interaction,
                             'El movimiento principal no puede quedar vacío.')
            return
        # El segundo movimiento vacío se borra: se guardan sólo los no vacíos.
        movements = [movement for movement in movements if movement]
        # Defer efímero antes de tocar Mongo: si la escritura tarda más de
        # 3 s, la confirmación no se pierde y se envía por followup.
        try:
            await interaction.response.defer(ephemeral=True, thinking=True)
        except discord.HTTPException:
            logger.warning('No pude diferir el envío del modal de movimientos')
            return
        try:
            await self.editor.save(movements)
        except PyMongoError:
            logger.exception('Fallo al guardar los movimientos de %s',
                             self.editor.owner_id)
            await self._reply(interaction,
                              'No pude guardar tus movimientos. Inténtalo de nuevo en un rato.')
            return
        # Reabrir el mismo botón precarga lo recién guardado.
        self.editor.names = movements
        await self._reply(interaction, '¡Movimientos guardados!')

    async def _reply(self, interaction, text):
        """Responde por followup tras el defer, siempre en efímero."""
        try:
            await interaction.followup.send(text, ephemeral=True)
        except discord.HTTPException:
            logger.warning('No pude confirmar el guardado de movimientos')

    async def _deny(self, interaction, text):
        """Responde siempre en efímero: nada de esto se ve en el canal."""
        try:
            await interaction.response.send_message(text, ephemeral=True)
        except discord.HTTPException:
            logger.warning('No pude responder al envío del modal de movimientos')


class SignatureEditor(discord.ui.View):
    """Botón 'Editar movimientos' visible en la cartelera pero utilizable sólo
    por su dueño: abre un modal privado, nunca repite los nombres en el canal
    y delega la persistencia en `save` (async callable(list[str]))."""

    def __init__(self, owner_id, names, slots, save):
        if slots not in (1, 2):
            raise ValueError('slots debe ser 1 o 2.')
        if len(names) > 2:
            raise ValueError('names admite como máximo 2 movimientos.')
        super().__init__(timeout=SIGNATURE_TIMEOUT)
        self.owner_id = owner_id
        self.names = [name for name in names if name][:slots]
        self.slots = slots
        self.save = save
        button = discord.ui.Button(label='Editar movimientos',
                                   style=discord.ButtonStyle.primary)
        button.callback = self.open_editor
        self.add_item(button)

    async def interaction_check(self, interaction):
        if interaction.user.id != self.owner_id:
            await self._deny(interaction,
                             'Sólo el dueño de esta firma puede editar sus movimientos.')
            return False
        return True

    async def open_editor(self, interaction):
        await interaction.response.send_modal(SignatureModal(self))

    async def _deny(self, interaction, text):
        try:
            await interaction.response.send_message(text, ephemeral=True)
        except discord.HTTPException:
            logger.warning('No pude responder al clic en Editar movimientos')
