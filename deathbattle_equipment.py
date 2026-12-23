"""Catálogo y persistencia del equipamiento de Death Battle."""
from copy import deepcopy
from dataclasses import dataclass
import secrets
import time

DAY = 86400
LEASE_SECONDS = 900
DAILY_ATTEMPTS = 3
MAX_COPIES = 5
BALANCE_VERSION = 1


@dataclass(frozen=True)
class Item:
    name: str
    description: str
    durability: int


ITEMS = {
    'bong': Item('🌿 Bong de Flip', '+4 PV por golpe; 16% de fallo adicional por ataque.', 8),
    'wrx': Item('🚙 Subaru WRX', 'Empiezas con 102 PV.', 10),
    'mangas': Item('📚 Mangas del Jaime', '19% de esquiva (máximo una por combate).', 12),
    'bat': Item('🏏 Bat de Pausobat', '+3 PV en tu tercer golpe exitoso.', 6),
    'protector': Item('🛡️ Protector escrotal de Ywok', 'Absorbe 4 PV del primer golpe de 25 PV o más.', 10),
    'gloves': Item('🥊 Guantes de boxeo de Invezzil', 'Tu primer crítico suma 13 PV en vez de 6.', 12),
    'metal': Item('⚙️ Armadura de metal de Pikasen', 'Absorbe 2 PV de cada uno de los primeros dos golpes recibidos.', 2),
    'shark': Item('🦈 Tiburón de peluche', 'Entre 1 y 5 XP extra por duelo elegible, incluso si pierdes.', 20),
    'wrench': Item('🔧 Llave de mecánico', '+8 PV en tu primer contraataque exitoso.', 10),
}
STARTER = ('mangas', 'bat', 'protector', 'gloves')


def initial_state(key):
    return {
        '_id': key, 'equipped': None,
        'inventory': {item: [ITEMS[item].durability] for item in STARTER},
        'collected': list(STARTER), 'attempts': {}, 'bonus_xp': 0,
    }


def equipped_item(state):
    item = state.get('equipped')
    return item if item in ITEMS and state.get('inventory', {}).get(item) else None


def active_lease(state, now):
    return state.get('lease_until', 0) > now


def settle_player(state, rival, now, item, reward_eligible, loot, xp):
    """Una copia nueva nunca restaura otra gastada. Las tiradas son externas."""
    state = deepcopy(state)
    inventory = state['inventory']
    news = []
    if item is not None:
        if equipped_item(state) != item:
            raise GearBusy('El equipo cambió durante el combate.')
        inventory[item][0] -= 1
        if inventory[item][0] == 0:
            inventory[item].pop(0)
        if not inventory[item]:
            state['equipped'] = None
            news.append(f'{ITEMS[item].name} se agotó.')
        else:
            news.append(f'{ITEMS[item].name}: {inventory[item][0]} usos restantes en la copia activa.')
    attempts = {key: at for key, at in state.get('attempts', {}).items() if now - at < DAY}
    key = str(rival)
    if reward_eligible and key not in attempts and len(attempts) < DAILY_ATTEMPTS:
        attempts[key] = now
        if item == 'shark':
            state['bonus_xp'] += xp
            news.append(f'🦈 Tiburoncito orgulloso: +{xp} XP.')
        if loot and len(inventory.get(loot, [])) < MAX_COPIES:
            inventory.setdefault(loot, []).append(ITEMS[loot].durability)
            if loot not in state['collected']:
                state['collected'].append(loot)
            news.append(f'🎁 Encontraste {ITEMS[loot].name}.')
    state['attempts'] = attempts
    state.pop('lease_id', None)
    state.pop('lease_until', None)
    return state, news


class GearBusy(Exception):
    """Un duelo concurrente ya reservó a alguno de los jugadores."""


class EquipmentStore:
    def __init__(self, collection, history):
        self.collection = collection
        self.history = history

    def _transaction(self, callback):
        with self.collection.database.client.start_session() as session:
            return session.with_transaction(callback)

    def profile(self, key, session=None):
        self.collection.update_one({'_id': key}, {'$setOnInsert': {
            k: v for k, v in initial_state(key).items() if k != '_id'
        }}, upsert=True, session=session)
        return self.collection.find_one({'_id': key}, session=session)

    def equip(self, key, item):
        def work(session):
            state = self.profile(key, session)
            if active_lease(state, time.time()):
                raise GearBusy('No puedes cambiar tu equipo durante un duelo.')
            if item is not None and not state['inventory'].get(item):
                return False
            self.collection.update_one({'_id': key}, {'$set': {'equipped': item}}, session=session)
            return True
        return self._transaction(work)

    def reserve(self, keys, duel_id):
        """Reserva ambos perfiles juntos; no se consume nada hasta el resultado."""
        now = time.time()
        def work(session):
            if self.history.find_one({'_id': duel_id}, session=session):
                raise GearBusy('Este duelo ya está registrado.')
            result = {}
            for i, key in enumerate(keys):
                state = self.profile(key, session)
                if active_lease(state, now):
                    raise GearBusy('Uno de los jugadores ya está en un duelo.')
                result[i] = equipped_item(state)
                self.collection.update_one({'_id': key}, {'$set': {
                    'lease_id': duel_id, 'lease_until': now + LEASE_SECONDS,
                }}, session=session)
            return result
        return self._transaction(work)

    def release(self, keys, duel_id):
        self.collection.update_many({'_id': {'$in': keys}, 'lease_id': duel_id},
                                    {'$unset': {'lease_id': '', 'lease_until': ''}})

    def bonus_xp(self, key):
        profile = self.collection.find_one({'_id': key}, {'bonus_xp': 1})
        return (profile or {}).get('bonus_xp', 0)

    def finish(self, keys, ids, duel_id, result, gear, reward_eligible):
        """Historial, desgaste, cupos, XP y loot se confirman o revierten juntos."""
        now = time.time()
        rolls = [(secrets.choice(tuple(ITEMS)) if secrets.randbelow(100) < 25 else None,
                  secrets.randbelow(5) + 1) for _ in keys]
        def work(session):
            prior = self.history.find_one({'_id': duel_id}, session=session)
            if prior:
                return False, {}
            news = {}
            bonus_xp = {}
            for i, key in enumerate(keys):
                state = self.collection.find_one({'_id': key}, session=session)
                if not state or state.get('lease_id') != duel_id or not active_lease(state, now):
                    raise GearBusy('La reserva del duelo dejó de ser válida.')
                loot, xp = rolls[i]
                before_xp = state.get('bonus_xp', 0)
                state, news[i] = settle_player(state, ids[1-i], now, gear.get(i),
                                                reward_eligible, loot, xp)
                bonus_xp[str(ids[i])] = state['bonus_xp'] - before_xp
                self.collection.replace_one({'_id': key}, state, session=session)
            self.history.insert_one(dict(result, _id=duel_id, equipment_bonus_xp=bonus_xp), session=session)
            return True, news
        return self._transaction(work)
