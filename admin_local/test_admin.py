import re

import mongomock
from bson import json_util
from server import BASE, SECTIONS, create_app, encode


def test_admin():
    db = mongomock.MongoClient().bot
    client = create_app(db).test_client()
    assert client.get('/').status_code == 403
    token = re.search('data-token="(.*?)"', client.get('/', base_url=BASE).text)[1]

    def send(action, row, origin=BASE):
        return client.post('/data/members', base_url=BASE, json=dict(action=action, **row),
                           headers={'Origin': origin, 'X-Admin': token}).status_code

    def first():
        result = client.get('/data/members?q=987654321012345678', base_url=BASE).json
        return result['rows'][0]

    for section in SECTIONS:
        assert client.get('/data/' + section, base_url=BASE).status_code == 200
    assert client.get('/data/other', base_url=BASE).status_code == 404
    new = dict(raw=encode(dict(id=987654321012345678, karma=1)))
    assert send('create', new, 'https://example.org') == 403
    assert send('create', new) == 204
    assert send('create', new) == 409
    row = first()
    doc = json_util.loads(row['raw'])
    assert doc['id'] == 987654321012345678
    row['raw'] = encode(dict(doc, karma=2))
    assert send('edit', row) == 204
    assert db.members.find_one()['karma'] == 2
    assert send('delete', row) == 409
    assert send('delete', first()) == 204
    assert db.members.count_documents({}) == 0


def test_profiles():
    db = mongomock.MongoClient().bot
    client = create_app(db).test_client()
    token = re.search('data-token="(.*?)"', client.get('/', base_url=BASE).text)[1]
    path = '/data/deathbattle_signatures'
    db.deathbattle_history.insert_one(dict(scope='guild:1', winner=dict(key='user:2', name='Javi')))
    doc = dict(_id='guild:1:user:2', moves=['Salto'], cv=1, extra='conservar')
    doc['class'] = 'Mago'

    def save(action, version=None):
        return client.post(path, base_url=BASE, json=dict(raw=encode(doc), action=action, version=version),
                           headers={'Origin': BASE, 'X-Admin': token}).status_code

    assert save('create') == 204
    result = client.get(path + '?q=javi', base_url=BASE).json
    assert result['profiles']['names'][doc['_id']] == 'Javi'
    row = result['rows'][0]
    doc['class'] = 'Miembro de Akatsuki'
    assert save('edit', row['version']) == 400
    doc['class'] = 'Ninja'
    doc['moves'] = ['a' * 61]
    assert save('edit', row['version']) == 400
    doc['moves'] = [' Uno ', 'Dos']
    doc['battle_title'] = 'Pacifista'
    assert save('edit', row['version']) == 204
    saved = db.deathbattle_signatures.find_one()
    assert saved['moves'] == ['Uno', 'Dos']
    assert saved['class_revision'] == 2 and saved['extra'] == 'conservar'
    assert saved['cv'] == 1


def test_secret_santa(monkeypatch):
    import io
    import urllib.error

    monkeypatch.setenv('DISCORD_TOKEN', 'test')
    def member(req, timeout):
        if req.full_url.endswith('/99'):
            raise urllib.error.HTTPError(req.full_url, 404, 'missing', {}, None)
        assert req.full_url.endswith('/guilds/42/members/123456789012345678')
        return io.BytesIO(b'{"user":{"username":"Ana"}}')

    monkeypatch.setattr('urllib.request.urlopen', member)
    db = mongomock.MongoClient().bot
    client = create_app(db).test_client()
    token = re.search('data-token="(.*?)"', client.get('/', base_url=BASE).text)[1]

    def change(action, edition='club', guild='42', **fields):
        return client.post('/data/secret_santa', base_url=BASE,
                           json=dict(action=action, raw=encode(dict(guild_id=guild, edition=edition, **fields))),
                           headers={'Origin': BASE, 'X-Admin': token}).status_code

    assert change('create') == 204
    assert change('create', 'otra') == 409
    assert change('create', guild='43') == 204
    uid = '123456789012345678'
    assert change('join', user_id='abc') == 400
    assert change('join', user_id='99') == 400
    assert change('join', user_id=uid) == 200
    assert change('join', user_id=uid) == 409
    assert db.secret_santa.find_one({'_id': '42:club'})['players'] == [int(uid)]
    db.members.insert_one({'id': 1, 'name': 'Ana'})
    rows = client.get('/data/secret_santa', base_url=BASE).json['rows']
    assert any(row['participants'] == [{'id': uid, 'name': 'Ana'}] for row in rows)
    assert change('close') == 204
    db.secret_santa.update_one({'_id': '42:club'}, {'$set': {'players': []}})
    assert change('join', user_id=uid) == 409
    assert change('open') == 204
    db.secret_santa.update_one({'_id': '42:club'}, {'$unset': {'open_for': ''},
                               '$set': {'pairs': {'1': 2, '2': 1}, 'players': [1, 2]}})
    assert change('open') == 409
    assert change('join', user_id=uid) == 409
    assert change('create', 'otra') == 204
    response = client.get('/data/secret_santa', base_url=BASE)
    assert 'Sorteado' in response.text and 'pairs' not in response.text
    assert [r['participants'] for r in response.json['rows'] if r['participants']] == [
        [{'id': '1', 'name': 'Ana'}, {'id': '2', 'name': None}]]


def test_discord_user(monkeypatch):
    from io import BytesIO
    client = create_app(mongomock.MongoClient().bot).test_client()
    token = re.search('data-token="(.*?)"', client.get('/', base_url=BASE).text)[1]
    monkeypatch.setenv('DISCORD_TOKEN', 'fake')

    def reply(req, timeout):
        assert req.get_header('Authorization') == 'Bot fake'
        assert req.full_url == 'https://discord.com/api/v10/users/42'
        return BytesIO(b'{"username":"ana","global_name":"Ana","avatar":"abc"}')

    monkeypatch.setattr('urllib.request.urlopen', reply)
    url = '/discord/users/42'
    assert client.get(url, base_url=BASE).status_code == 403
    result = client.get(url, base_url=BASE, headers={'X-Admin': token})
    assert result.json == dict(name='Ana', avatar='https://cdn.discordapp.com/avatars/42/abc.png?size=64')
    monkeypatch.delenv('DISCORD_TOKEN')
    assert client.get(url, base_url=BASE, headers={'X-Admin': token}).status_code == 503


def test_guilds(monkeypatch):
    from io import BytesIO
    client = create_app(mongomock.MongoClient().bot).test_client()
    monkeypatch.setenv('DISCORD_TOKEN', 'fake')
    def reply(req, timeout):
        assert req.get_header('Authorization') == 'Bot fake'
        return BytesIO(b'[{"id":"134687470733230080","name":"Club","owner":false}]')

    monkeypatch.setattr('urllib.request.urlopen', reply)
    assert client.get('/guilds', base_url=BASE).json == [dict(id='134687470733230080', name='Club')]
    monkeypatch.delenv('DISCORD_TOKEN')
    assert client.get('/guilds', base_url=BASE).status_code == 503


def test_user_names():
    db = mongomock.MongoClient().bot
    client = create_app(db).test_client()
    uid = 987654321012345678
    db.members.insert_one(dict(id=uid, name='Ana'))
    db.uncles.insert_one(dict(id=uid, name='Ani'))
    db.deathbattle_history.insert_one(dict(scope='guild:4', winner=dict(key=f'user:{uid}', name='Luna'),
                                          loser=dict(key='user:2', name='Luis')))
    db.deathbattle_champions.insert_one(dict(_id=4, user_id=uid))
    db.actions.insert_one(dict(author=uid, user=2))
    db.actions.insert_one(dict(author=3, user=4))

    def row(section, term):
        result = client.get('/data/' + section, query_string={'q': term}, base_url=BASE).json
        assert result['total'] == 1
        return result['rows'][0]

    for section in ('intros', 'inv', 'exp'):
        db[section].insert_one(dict(id=uid))
        assert row(section, 'ana')['users'] == {'id': 'Ana'}
    assert row('members', 'Ana')['users']['id'] == 'Ana'
    assert row('uncles', 'Ani')['users']['id'] == 'Ani'
    assert row('deathbattle_champions', 'luna')['users']['user_id'] == 'Luna'
    action = row('actions', 'LUIS')
    assert action['users'] == {'author': 'Ana', 'user': 'Luis'}
    assert json_util.loads(action['raw'])['author'] == uid
    assert row('actions', '3')['users']['author'] == 'Sin nombre'


def test_name_cache_and_refresh(monkeypatch):
    from unittest.mock import Mock

    db = mongomock.MongoClient().bot
    client = create_app(db).test_client()
    db.exp.insert_one(dict(id=2, exp=10))
    db.members.insert_one(dict(id=1, name='Ana'))
    history = Mock(wraps=db.deathbattle_history.find)
    monkeypatch.setattr(db.deathbattle_history, 'find', history)

    def name(query=''):
        return client.get('/data/exp' + query, base_url=BASE).json['rows'][0]['users']['id']

    assert client.get('/data/members', base_url=BASE).json['total'] == 1
    assert history.call_count == 0
    assert name() == 'Sin nombre'
    client.get('/data/deathbattle_signatures', base_url=BASE)
    assert name() == 'Sin nombre'
    assert history.call_count == 1
    db.uncles.insert_one(dict(id=2, name='Luis'))
    assert name('?refresh=1') == 'Luis'
    token = re.search('data-token="(.*?)"', client.get('/', base_url=BASE).text)[1]
    response = client.post('/data/members', base_url=BASE,
                           json=dict(action='create', raw=encode(dict(id=2, name='Leo', karma=0))),
                           headers={'Origin': BASE, 'X-Admin': token})
    assert response.status_code == 204
    assert name() == 'Leo'


def test_page_totals(monkeypatch):
    from unittest.mock import Mock

    db = mongomock.MongoClient().bot
    client = create_app(db).test_client()
    db.members.insert_many(dict(id=i, name='Ana') for i in range(23))
    count = Mock(wraps=db.members.count_documents)
    monkeypatch.setattr(db.members, 'count_documents', count)
    for page, length in enumerate([20, 3, 0]):
        result = client.get(f'/data/members?page={page}', base_url=BASE).json
        assert result['total'] == 23
        assert len(result['rows']) == length
    assert count.call_count == 2


def test_manual_sync(monkeypatch):
    from io import BytesIO
    from urllib.error import HTTPError

    db = mongomock.MongoClient().bot
    db.members.insert_one(dict(id=42, name='Alias'))
    db.actions.insert_one(dict(author=42, user=43))
    db.deathbattle_history.insert_one(dict(scope='guild:1', winner=dict(key='user:43', name='Antes'),
                                          loser=dict(key='npc:4', name='NPC')))
    db.deathbattle_signatures.insert_one(dict(_id='guild:1:user:44'))
    db.secret_santa.insert_one(dict(_id='1:test', players=['45', '42']))
    client = create_app(db).test_client()
    html = client.get('/', base_url=BASE).text
    assert 'id="sync"' in html
    token = re.search('data-token="(.*?)"', html)[1]

    def post(path):
        return client.post('/discord/' + path, base_url=BASE, json={},
                           headers={'Origin': BASE, 'X-Admin': token})

    monkeypatch.delenv('DISCORD_TOKEN', raising=False)
    assert post('sync').status_code == 503
    monkeypatch.setenv('DISCORD_TOKEN', 'fake')
    assert client.post('/discord/users/43', base_url=BASE, json={}).status_code == 403
    assert client.get('/data/actions', base_url=BASE).json['rows'][0]['users']['user'] == 'Antes'
    replies = iter([b'{"username":"Ana","avatar":"abc"}', b'{"username":"Eva","avatar":null}'])

    def reply(req, timeout):
        return BytesIO(next(replies))

    monkeypatch.setattr('urllib.request.urlopen', reply)
    assert post('users/43').status_code == 200
    assert post('users/43').status_code == 200
    assert db.members.count_documents({'id': 43}) == 1
    saved = db.members.find_one({'id': 43})
    assert saved['discord_name'] == 'Eva' and saved['discord_synced_at']
    assert saved['karma'] == 0 and saved['description'] == ''
    assert saved['avatar_url'].endswith('/embed/avatars/0.png')

    db.members.update_one({'id': 42}, {'$set': {'karma': 17, 'description': 'Bio'}})
    monkeypatch.setattr('urllib.request.urlopen', lambda req, timeout: BytesIO(b'{"username":"Alex"}'))
    assert post('users/42').status_code == 200
    existing = db.members.find_one({'id': 42})
    assert existing['name'] == 'Alias' and existing['discord_name'] == 'Alex'
    assert existing['karma'] == 17 and existing['description'] == 'Bio'
    assert post('users/9223372036854775808').status_code == 400

    def missing(req, timeout):
        raise HTTPError(req.full_url, 404, 'missing', {}, None)

    monkeypatch.setattr('urllib.request.urlopen', missing)
    assert post('users/43').status_code == 404
    assert db.members.find_one({'id': 43}) == saved
    result = client.get('/data/actions?q=Eva', base_url=BASE).json
    assert result['avatars'] == {'43': saved['avatar_url'], '42': existing['avatar_url']}
    assert result['rows'][0]['users'] == {'author': 'Alias', 'user': 'Eva'}


def test_sync_waits_in_background(monkeypatch):
    from datetime import datetime
    from io import BytesIO
    from threading import Event
    from types import SimpleNamespace
    from urllib.error import HTTPError
    import server

    db = mongomock.MongoClient().bot
    db.members.insert_one(dict(id=42, discord_synced_at=datetime.now()))
    db.actions.insert_one(dict(author=42, user=43))
    db.deathbattle_signatures.insert_one(dict(_id='guild:1:user:44'))
    db.secret_santa.insert_one(dict(_id='1:test', players=['45', '42']))
    client = create_app(db).test_client()
    token = re.search('data-token="(.*?)"', client.get('/', base_url=BASE).text)[1]
    waiting, resume = Event(), Event()
    calls, delays = [], []

    def sleep(delay):
        delays.append(delay)
        waiting.set()
        assert resume.wait(3)

    def reply(req, timeout):
        calls.append(req.full_url.split('/')[-1])
        if len(calls) == 1:
            raise HTTPError(req.full_url, 429, 'limit', {'Retry-After': '31'}, None)
        if calls[-1] == '45':
            raise HTTPError(req.full_url, 404, 'missing', {}, None)
        return BytesIO(b'{"username":"Eva"}')

    monkeypatch.setattr(server, 'time', SimpleNamespace(monotonic=lambda: sum(delays), sleep=sleep))
    monkeypatch.setenv('DISCORD_TOKEN', 'fake')
    monkeypatch.setattr('urllib.request.urlopen', reply)

    def start():
        return client.post('/discord/sync', base_url=BASE, json={},
                           headers={'Origin': BASE, 'X-Admin': token})

    assert start().status_code == 202
    assert waiting.wait(2)
    other = client.application.test_client()
    assert other.get('/discord/sync', base_url=BASE).json['running']
    assert other.get('/data/members', base_url=BASE).status_code == 200
    assert start().json['total'] == 4
    resume.set()
    for _ in range(100):
        state = other.get('/discord/sync', base_url=BASE).json
        if not state['running']:
            break
        Event().wait(.01)
    assert state == dict(running=False, total=4, saved=3, missing=1, failed=0, error=None)
    assert delays == [31]
    assert calls == ['43', '43', '44', '45', '42']
