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
