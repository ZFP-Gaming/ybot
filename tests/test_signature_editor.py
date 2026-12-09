import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from pymongo.errors import PyMongoError

import signature_editor
from signature_editor import SignatureEditor, SignatureModal, clean_signature


class FakeFollowup:
    def __init__(self):
        self.messages = []
        self.send = AsyncMock(side_effect=self._send)

    async def _send(self, content=None, **kwargs):
        self.messages.append((content, kwargs))


class FakeResponse:
    def __init__(self):
        self.modal = None
        self.messages = []
        self.defers = []
        self.send_modal = AsyncMock(side_effect=self._send_modal)
        self.send_message = AsyncMock(side_effect=self._send_message)
        self.defer = AsyncMock(side_effect=self._defer)

    async def _send_modal(self, modal):
        self.modal = modal

    async def _send_message(self, content=None, **kwargs):
        self.messages.append((content, kwargs))

    async def _defer(self, **kwargs):
        self.defers.append(kwargs)


def interaction(user_id):
    return SimpleNamespace(user=SimpleNamespace(id=user_id),
                           response=FakeResponse(),
                           followup=FakeFollowup())


def submitted_modal(editor, values):
    modal = SignatureModal(editor)
    inputs = modal._inputs()
    assert len(inputs) == len(values)
    for text_input, value in zip(inputs, values):
        # `value` es de sólo lectura en discord.py; el despacho real escribe
        # `_value` al refrescar el modal, así que el doble hace lo mismo.
        text_input._value = value
    return modal


class CleanSignatureTests(unittest.TestCase):
    def test_trims_and_allows_unicode_braces_markdown(self):
        self.assertEqual(clean_signature('  **{Golpe Solar}** ☄️ '), '**{Golpe Solar}** ☄️')

    def test_empty_becomes_empty_string(self):
        self.assertEqual(clean_signature('   '), '')
        self.assertEqual(clean_signature(None), '')

    def test_rejects_newlines(self):
        with self.assertRaises(ValueError):
            clean_signature('Golpe\nSolar')

    def test_rejects_over_60_chars(self):
        with self.assertRaises(ValueError):
            clean_signature('x' * 61)


class SignatureEditorTests(unittest.IsolatedAsyncioTestCase):
    async def test_constructor_validates_slots(self):
        with self.assertRaises(ValueError):
            SignatureEditor(1, [], 3, AsyncMock())
        with self.assertRaises(ValueError):
            SignatureEditor(1, ['a', 'b', 'c'], 2, AsyncMock())

    async def test_constructor_keeps_names_within_slots(self):
        editor = SignatureEditor(1, ['a', 'b'], 1, AsyncMock())
        self.assertEqual(editor.names, ['a'])
        self.assertEqual(editor.slots, 1)
        self.assertEqual(editor.timeout, signature_editor.SIGNATURE_TIMEOUT)
        buttons = [child for child in editor.children
                   if isinstance(child, __import__('discord').ui.Button)]
        self.assertEqual(len(buttons), 1)
        self.assertEqual(buttons[0].label, 'Editar movimientos')

    async def test_non_owner_cannot_click(self):
        editor = SignatureEditor(1, [], 2, AsyncMock())
        other = interaction(2)
        self.assertFalse(await editor.interaction_check(other))
        content, kwargs = other.response.messages[0]
        self.assertIn('dueño', content)
        self.assertTrue(kwargs.get('ephemeral'))

    async def test_owner_can_click(self):
        editor = SignatureEditor(1, [], 2, AsyncMock())
        self.assertTrue(await editor.interaction_check(interaction(1)))

    async def test_button_opens_private_modal(self):
        editor = SignatureEditor(1, [], 2, AsyncMock())
        button = [child for child in editor.children
                  if isinstance(child, __import__('discord').ui.Button)][0]
        owner = interaction(1)
        await button.callback(owner)
        self.assertIsInstance(owner.response.modal, SignatureModal)
        self.assertEqual(owner.response.messages, [])

    async def test_modal_builds_dynamic_inputs(self):
        editor = SignatureEditor(1, ['Golpe'], 2, AsyncMock())
        modal = SignatureModal(editor)
        inputs = modal._inputs()
        self.assertEqual(len(inputs), 2)
        self.assertTrue(inputs[0].required)
        self.assertEqual(inputs[0].value if hasattr(inputs[0], 'value') else inputs[0].default, 'Golpe')
        self.assertFalse(inputs[1].required)
        self.assertEqual(inputs[1].default, '')
        single = SignatureModal(SignatureEditor(1, [], 1, AsyncMock()))
        self.assertEqual(len(single._inputs()), 1)

    async def test_submit_denies_non_owner(self):
        save = AsyncMock()
        editor = SignatureEditor(1, ['a'], 2, save)
        modal = submitted_modal(editor, ['x', 'y'])
        other = interaction(2)
        await modal.on_submit(other)
        save.assert_not_awaited()
        self.assertIn('dueño', other.response.messages[0][0])

    async def test_submit_rejects_newline_and_empty_first(self):
        save = AsyncMock()
        editor = SignatureEditor(1, [], 2, save)
        bad = interaction(1)
        await submitted_modal(editor, ['Golpe\nSolar', '']).on_submit(bad)
        save.assert_not_awaited()
        self.assertIn('saltos', bad.response.messages[0][0])
        empty = interaction(1)
        await submitted_modal(editor, ['   ', '']).on_submit(empty)
        save.assert_not_awaited()
        self.assertIn('principal', empty.response.messages[0][0])

    async def test_submit_trims_and_deletes_empty_second(self):
        save = AsyncMock()
        editor = SignatureEditor(1, ['viejo', 'viejo2'], 2, save)
        owner = interaction(1)
        await submitted_modal(editor, ['  Golpe Solar  ', '   ']).on_submit(owner)
        save.assert_awaited_once_with(['Golpe Solar'])
        self.assertEqual(owner.response.defers,
                         [{'ephemeral': True, 'thinking': True}])
        content, kwargs = owner.followup.messages[0]
        self.assertEqual(content, '¡Movimientos guardados!')
        self.assertTrue(kwargs.get('ephemeral'))
        # Reabrir el mismo botón precarga lo recién guardado.
        self.assertEqual(editor.names, ['Golpe Solar'])

    async def test_reopen_precarga_movimientos_guardados(self):
        editor = SignatureEditor(1, ['a'], 2, AsyncMock())
        owner = interaction(1)
        await submitted_modal(editor, ['uno', 'dos']).on_submit(owner)
        modal = SignatureModal(editor)
        inputs = modal._inputs()
        self.assertEqual(inputs[0].default, 'uno')
        self.assertEqual(inputs[1].default, 'dos')

    async def test_submit_allows_unicode_braces_markdown(self):
        save = AsyncMock()
        editor = SignatureEditor(1, [], 2, save)
        owner = interaction(1)
        await submitted_modal(editor, ['**{Golpe}** ☄️', '_Patada_ 🌙']).on_submit(owner)
        save.assert_awaited_once_with(['**{Golpe}** ☄️', '_Patada_ 🌙'])

    async def test_submit_handles_pymongo_error(self):
        save = AsyncMock(side_effect=PyMongoError('down'))
        editor = SignatureEditor(1, [], 1, save)
        owner = interaction(1)
        await submitted_modal(editor, ['Golpe']).on_submit(owner)
        save.assert_awaited_once()
        content, kwargs = owner.followup.messages[0]
        self.assertIn('No pude guardar', content)
        self.assertTrue(kwargs.get('ephemeral'))
        # Sin guardado no hay precarga nueva.
        self.assertEqual(editor.names, [])


if __name__ == '__main__':
    unittest.main()
