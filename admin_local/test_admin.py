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


def test_secret_santa():
    db = mongomock.MongoClient().bot
    client = create_app(db).test_client()
    token = re.search('data-token="(.*?)"', client.get('/', base_url=BASE).text)[1]

    def change(action, edition='club', guild='42'):
        return client.post('/data/secret_santa', base_url=BASE,
                           json=dict(action=action, raw=encode(dict(guild_id=guild, edition=edition))),
                           headers={'Origin': BASE, 'X-Admin': token}).status_code

    assert change('create') == 204
    assert change('create', 'otra') == 409
    assert change('create', guild='43') == 204
    assert change('close') == 204
    assert change('open') == 204
    db.secret_santa.update_one({'_id': '42:club'}, {'$unset': {'open_for': ''},
                               '$set': {'pairs': {'1': 2, '2': 1}, 'players': [1, 2]}})
    assert change('open') == 409
    assert change('create', 'otra') == 204
    db.members.insert_one({'id': 1, 'name': 'Ana'})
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
