import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
from pymongo.errors import PyMongoError

from class_picker import ClassPicker


class Response:
    def __init__(self):
        self.messages = []
        self.defer = AsyncMock()
        self.send_message = AsyncMock(side_effect=self._send)

    async def _send(self, content, **kwargs):
        self.messages.append((content, kwargs))


def interaction(user_id):
    followup = SimpleNamespace(send=AsyncMock())
    return SimpleNamespace(user=SimpleNamespace(id=user_id),
                           response=Response(), followup=followup)


class ClassPickerTests(unittest.IsolatedAsyncioTestCase):
    def buttons(self, picker):
        return [child for child in picker.children
                if isinstance(child, discord.ui.Button)]

    async def test_buttons_deduplicate_and_add_current_only_when_present(self):
        picker = ClassPicker(71, ['Mage', 'Rogue', 'Cleric', 'Mage'], None, AsyncMock())
        self.assertEqual([button.label for button in self.buttons(picker)],
                         ['Mage', 'Rogue', 'Cleric'])
        with_current = ClassPicker(72, ['Mage', 'Rogue', 'Cleric'], 'Warrior', AsyncMock())
        self.assertEqual([button.label for button in self.buttons(with_current)],
                         ['Mage', 'Rogue', 'Cleric', 'Conservar clase actual'])
        self.assertEqual(with_current.children[-1].style, discord.ButtonStyle.secondary)

    async def test_rejects_too_many_or_non_string_options(self):
        with self.assertRaises(ValueError):
            ClassPicker(1, ['a', 'b'], None, AsyncMock())
        with self.assertRaises(ValueError):
            ClassPicker(1, ['a', None, 'c'], None, AsyncMock())
        with self.assertRaises(ValueError):
            ClassPicker(1, ['a', 'b', 'c'], 'b', AsyncMock())

    async def test_non_owner_is_denied_ephemerally(self):
        redeem = AsyncMock(return_value=True)
        picker = ClassPicker(10, ['Mage', 'Rogue', 'Cleric'], None, redeem)
        other = interaction(11)
        self.assertFalse(await picker.interaction_check(other))
        redeem.assert_not_awaited()
        self.assertTrue(other.response.messages[0][1]['ephemeral'])

    async def test_choice_calls_redeem_and_closes(self):
        redeem = AsyncMock(return_value=True)
        picker = ClassPicker(20, ['Mage', 'Cleric', 'Wizard'], 'Rogue', redeem)
        owner = interaction(20)
        await self.buttons(picker)[0].callback(owner)
        redeem.assert_awaited_once_with('Mage')
        self.assertTrue(picker.is_finished())
        self.assertEqual(picker.children, [])
        owner.followup.send.assert_awaited_once()
        self.assertTrue(owner.followup.send.call_args.kwargs['ephemeral'])

    async def test_false_result_closes_and_reports_expired(self):
        redeem = AsyncMock(return_value=False)
        picker = ClassPicker(21, ['Mage', 'Rogue', 'Cleric'], None, redeem)
        owner = interaction(21)
        await self.buttons(picker)[0].callback(owner)
        self.assertTrue(picker.is_finished())
        self.assertIn('venció', owner.followup.send.call_args.args[0])

    async def test_shared_views_use_redeem_bool_contract(self):
        redeem = AsyncMock(side_effect=[True, False])
        first = ClassPicker(303, ['Mage', 'Rogue', 'Cleric'], None, redeem)
        second = ClassPicker(303, ['Mage', 'Rogue', 'Cleric'], None, redeem)
        await self.buttons(first)[0].callback(interaction(303))
        expired = interaction(303)
        await self.buttons(second)[0].callback(expired)
        self.assertEqual(redeem.await_count, 2)
        self.assertIn('venció', expired.followup.send.call_args.args[0])
        self.assertTrue(first.is_finished())
        self.assertTrue(second.is_finished())

    async def test_timeout_never_redeems(self):
        redeem = AsyncMock()
        picker = ClassPicker(404, ['Mage', 'Rogue', 'Cleric'], None, redeem)
        message = SimpleNamespace(edit=AsyncMock())
        picker.message = message
        await picker.on_timeout()
        redeem.assert_not_awaited()
        self.assertTrue(picker.is_finished())
        self.assertEqual(picker.children, [])
        message.edit.assert_awaited_once_with(view=picker)

    async def test_defer_failure_does_not_redeem(self):
        redeem = AsyncMock(return_value=True)
        picker = ClassPicker(505, ['Mage', 'Rogue', 'Cleric'], None, redeem)
        owner = interaction(505)
        owner.response.defer.side_effect = discord.HTTPException(
            SimpleNamespace(status=500, reason='failed'), 'failed')
        await self.buttons(picker)[0].callback(owner)
        redeem.assert_not_awaited()
        owner.followup.send.assert_not_awaited()

    async def test_persistence_error_does_not_report_success(self):
        redeem = AsyncMock(side_effect=PyMongoError('database unavailable'))
        picker = ClassPicker(606, ['Mage', 'Rogue', 'Cleric'], None, redeem)
        owner = interaction(606)
        await self.buttons(picker)[0].callback(owner)
        self.assertIn('No se pudo guardar', owner.followup.send.call_args.args[0])
        self.assertNotIn('confirmada', owner.followup.send.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
