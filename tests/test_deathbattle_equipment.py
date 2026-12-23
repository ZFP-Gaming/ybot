import random
import unittest
from unittest.mock import AsyncMock, Mock
from types import SimpleNamespace

from deathbattle import simulate_battle, starting_hp
from deathbattle_equipment import (
    DAY, ITEMS, MAX_COPIES, EquipmentStore, GearBusy, initial_state, settle_player,
)
from cogs.deathbattle import DuelConsent


class EquipmentEngineTests(unittest.TestCase):
    def test_wrx_initial_hp_and_damage_invariants(self):
        self.assertEqual(starting_hp({0: 'wrx'}), (102, 100))
        for gear in ITEMS:
            for seed in range(100):
                prev = starting_hp({0: gear})
                turns = list(simulate_battle(random.Random(seed), gear={0: gear}))
                for turn in turns:
                    defender = 1 - turn.attacker
                    self.assertEqual(prev[defender] - turn.hp[defender], turn.damage)
                    self.assertEqual(prev[turn.attacker], turn.hp[turn.attacker])
                    self.assertGreaterEqual(min(turn.hp), 0)
                    prev = turn.hp
                self.assertTrue(0 in turns[-1].hp or turns[-1].defender_fled)

    def test_effects_exclude_all_equipment(self):
        for effect in ('buff', 'nerf'):
            effects = {0: effect}
            a = list(simulate_battle(random.Random(10), effects=effects))
            b = list(simulate_battle(random.Random(10), effects=effects, gear={0: 'wrx', 1: 'bong'}))
            self.assertEqual([(t.hp, t.event) for t in a], [(t.hp, t.event) for t in b])

    def test_special_events_bounded_and_reachable(self):
        labels = {'bat': 'Pausobatazo', 'protector': 'joyas familiares',
                  'gloves': 'Invezzil Special', 'metal': 'armadura aguanta',
                  'wrench': 'ajusta las tuercas', 'bong': 'Bong de Flip'}
        for gear, label in labels.items():
            counts = []
            for seed in range(200):
                turns = list(simulate_battle(random.Random(seed), gear={0: gear}))
                counts.append(sum(label in t.event for t in turns))
            self.assertGreater(max(counts), 0, gear)
            if gear != 'bong':
                self.assertLessEqual(max(counts), 2 if gear == 'metal' else 1, gear)

    def test_balance_over_many_seeds(self):
        for gear in ITEMS:
            rng = random.Random(2026)
            wins = sum(list(simulate_battle(rng, gear={0: gear}))[-1].attacker == 0
                       for _ in range(8000))
            self.assertTrue(0.47 <= wins / 8000 <= 0.59, (gear, wins))


class EquipmentStateTests(unittest.TestCase):
    def test_starter_and_finite_durability(self):
        state = initial_state('guild:1:user:1')
        state['inventory']['metal'] = [2]
        state['equipped'] = 'metal'
        for count in (1, 0):
            state, _ = settle_player(state, 2, 10000, 'metal', False, 'bat', 5)
            self.assertEqual(state['inventory']['metal'], [count] if count else [])
        self.assertIsNone(state['equipped'])
        with self.assertRaises(GearBusy):
            settle_player(state, 2, 10100, 'metal', False, None, 1)

    def test_shark_reward_and_loot_caps_even_on_repeated_rivals(self):
        state = initial_state('guild:1:user:1')
        state['inventory']['shark'] = [20]
        state['equipped'] = 'shark'
        for rival in (2, 2, 3, 4, 5):
            state, _ = settle_player(state, rival, 10000, 'shark', True, 'wrench', 5)
        self.assertEqual(state['bonus_xp'], 15)
        self.assertEqual(state['inventory']['wrench'], [10, 10, 10])
        self.assertEqual(state['inventory']['shark'], [15])
        state, _ = settle_player(state, 2, 10000 + DAY, 'shark', True, None, 1)
        self.assertEqual(state['bonus_xp'], 16)

    def test_loot_copy_limit_and_disabled_gear(self):
        state = initial_state('guild:1:user:1')
        state['inventory']['bat'] = [6] * MAX_COPIES
        state['equipped'] = 'bat'
        state, news = settle_player(state, 2, 10000, None, True, 'bat', 3)
        self.assertEqual(state['inventory']['bat'], [6] * MAX_COPIES)
        self.assertEqual(news, [])
        self.assertEqual(state['equipped'], 'bat')

    def test_finish_commits_both_players_and_history(self):
        history, collection = Mock(), Mock()
        history.find_one.return_value = None
        store = EquipmentStore(collection, history)
        store._transaction = lambda work: work(Mock())
        states = {key: initial_state(key) for key in ('a', 'b')}
        for state in states.values():
            state['lease_id'] = 123
            state['lease_until'] = float('inf')
            state['equipped'] = 'bat'
        collection.find_one.side_effect = lambda query, **kwargs: states[query['_id']]
        ok, _ = store.finish(['a', 'b'], [1, 2], 123, {'scope': 'guild:1'},
                             {0: 'bat', 1: 'bat'}, False)
        self.assertTrue(ok)
        self.assertEqual(collection.replace_one.call_count, 2)
        for call in collection.replace_one.call_args_list:
            self.assertEqual(call.args[1]['inventory']['bat'], [5])
            self.assertNotIn('lease_id', call.args[1])
            self.assertEqual(call.args[1]['attempts'], {})
        history.insert_one.assert_called_once()

    def test_duplicate_result_is_noop(self):
        history = Mock()
        history.find_one.return_value = {'_id': 1}
        collection = Mock()
        store = EquipmentStore(collection, history)
        store._transaction = lambda work: work(Mock())
        self.assertEqual(store.finish(['a', 'b'], [1, 2], 1, {}, {}, True), (False, {}))
        collection.replace_one.assert_not_called()
        history.insert_one.assert_not_called()


class ConsentTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_rival_can_accept_and_cannot_accept_twice(self):
        view = DuelConsent(1, 2)
        response = AsyncMock()
        stranger = SimpleNamespace(user=SimpleNamespace(id=3), response=response)
        await view.children[0].callback(stranger)
        self.assertFalse(view.accepted)
        response.send_message.assert_awaited_once()
        rival = SimpleNamespace(user=SimpleNamespace(id=2), response=AsyncMock())
        await view.children[0].callback(rival)
        self.assertTrue(view.accepted)
        rival.response.edit_message.assert_awaited_once()
        await view.children[0].callback(rival)
        rival.response.send_message.assert_awaited_once()
