import hashlib
import json
import urllib.request
import os
import re
import secrets
import sys
import time
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock, Thread

from bson import BSON, ObjectId, json_util
from bson.errors import BSONError
from dotenv import load_dotenv
from flask import Flask, abort, jsonify, render_template, request
from pymongo import MongoClient
from pymongo.errors import DuplicateKeyError, PyMongoError
from waitress import serve

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deathbattle_profiles import BATTLE_CLASSES, AKATSUKI_CLASS, AKATSUKI_USER_ID, available_classes
from deathbattle_honors import HONORS

BASE = 'http://127.0.0.1:8787'
# Etiqueta, columnas y plantilla para altas.
SECTIONS = {
    'members': ('Miembros', 'id name karma description', dict(id=0, name='', karma=0, description='')),
    'actions': ('Acciones de karma', 'author user updated_at', dict(author=0, user=0, updated_at=datetime.now(timezone.utc))),
    'intros': ('Entradas de voz', 'id effect', dict(id=0, effect='')),
    'uncles': ('Tíos', 'id name points', dict(id=0, name='', points=0)),
    'inv': ('Inventarios', 'id monedas madera roca mineral', dict(id=0, monedas=0, madera=0, roca=0, mineral=0)),
    'objetos': ('Objetos', 'nombre elemento daño', {'nombre':'', 'elemento':'', 'daño':0}),
    'exp': ('Experiencia', 'id exp', dict(id=0, exp=0)),
    'deathbattle_signatures': ('Perfiles y firmas', '_id class cv moves battle_title', dict(cv=0, moves=[])),
    'deathbattle_history': ('Combates', 'finished_at winner.name loser.name final turns', dict(_id=0, scope='guild:0', winner={'name':'','key':''}, loser={'name':'','key':''}, finished_at=datetime.now(timezone.utc))),
    'deathbattle_champions': ('Campeones', '_id user_id crowned_at streak', dict(_id=0, user_id=0, crowned_at=datetime.now(timezone.utc), streak=None)),
    'secret_santa': ('Amigo secreto', 'guild_id edition status inscritos enviados', dict(guild_id='', edition='')),
    'settings': ('Configuración', 'name value _id enabled', dict(name='mode', value='safe')),
}


def encode(value):
    return json_util.dumps(value, json_options=json_util.CANONICAL_JSON_OPTIONS, ensure_ascii=False, indent=2)


def version(doc):
    return hashlib.sha256(BSON.encode(doc)).hexdigest()


def search(term, columns):
    if not term:
        return {}
    fields = set(columns.split()) | {'_id', 'scope', 'winner.key', 'loser.key', 'poster_id', 'moves'}
    choices = [{k: {'$regex': re.escape(term), '$options': 'i'}} for k in fields]
    if term.isdecimal() and int(term) < 2**63:
        choices.extend({k: int(term)} for k in fields)
    if ObjectId.is_valid(term):
        choices.append({'_id': ObjectId(term)})
    return {'$or': choices}


def validate(value):
    if isinstance(value, dict):
        for k, v in value.items():
            if not k or k.startswith('$') or '.' in k:
                raise ValueError
            validate(v)
    elif isinstance(value, list):
        for v in value:
            validate(v)


USER_FIELDS = {
    'members': ('id',), 'uncles': ('id',), 'intros': ('id',),
    'inv': ('id',), 'exp': ('id',), 'actions': ('author', 'user'),
    'deathbattle_champions': ('user_id',),
}


def valid_member_id(uid):
    return bool(re.fullmatch('[1-9][0-9]{0,18}', uid)) and int(uid) < 2**63


def player_ids(key, rows):
    for row in rows:
        for field in USER_FIELDS.get(key, ()):
            yield str(row.get(field))
        if key == 'secret_santa':
            yield from map(str, row.get('players', []))
        elif key == 'deathbattle_signatures':
            match = re.fullmatch(r'(?:guild|dm):[0-9]+:user:([0-9]+)', str(row['_id']))
            if match:
                yield match[1]
        elif key == 'deathbattle_history':
            for side in ('winner', 'loser'):
                fighter = row.get(side) or {}
                match = re.fullmatch(r'user:([0-9]+)', str(fighter.get('key')))
                if match:
                    yield match[1]


def battle_names(db, discord):
    names = {}
    projection = {'_id': 0, 'scope': 1, 'winner.key': 1, 'winner.name': 1,
                  'loser.key': 1, 'loser.name': 1}
    for fight in db.deathbattle_history.find({}, projection).sort('finished_at', -1):
        for side in ('winner', 'loser'):
            fighter = fight.get(side) or {}
            identity = f"{fight.get('scope')}:{fighter.get('key')}"
            if fighter.get('name') and re.fullmatch(r'(guild|dm):[0-9]+:user:[0-9]+', identity):
                names.setdefault(identity, fighter['name'])
    for identity in names:
        uid = identity.rsplit(':', 1)[1]
        if uid in discord:
            names[identity] = discord[uid]
    for row in db.deathbattle_signatures.find({}, {'_id': 1}):
        for uid in player_ids('deathbattle_signatures', [row]):
            if uid in discord:
                names[row['_id']] = discord[uid]
    return names


def user_names(db, fighters, discord):
    names = discord.copy()
    scoped = {}
    for identity, name in fighters.items():
        kind, scope, _, uid = identity.split(':')
        names.setdefault(uid, name)
        if kind == 'guild':
            scoped[(scope, uid)] = name
    for collection in (db.uncles, db.members):
        for row in collection.find({}, {'_id': 0, 'id': 1, 'name': 1}):
            if row.get('id') and row.get('name'):
                names[str(row['id'])] = row['name']
    return names, scoped


def profile_options(fighters):
    return dict(names=fighters, classes=BATTLE_CLASSES, titles=HONORS,
                exclusive=AKATSUKI_CLASS, owner=str(AKATSUKI_USER_ID))


def check_record(key, doc):
    def integer(n):
        return isinstance(n, int) and not isinstance(n, bool)

    for field in ('id', 'author', 'user', 'user_id', 'poster_id'):
        if field in doc and (not integer(doc[field]) or doc[field] <= 0):
            raise ValueError
    for field in ('karma', 'points', 'monedas', 'madera', 'roca', 'mineral', 'cv', 'class_revision'):
        if field in doc and not integer(doc[field]):
            raise ValueError
    for field in ('updated_at', 'finished_at', 'crowned_at'):
        if field in doc and not isinstance(doc[field], datetime):
            raise ValueError
    if key in ('members', 'inv', 'intros', 'uncles') and 'id' not in doc:
        raise ValueError
    if key == 'actions' and not {'author', 'user', 'updated_at'} <= doc.keys():
        raise ValueError
    if key == 'settings':
        if doc.get('name') == 'mode' and doc.get('value') not in ('safe', 'nsfw'):
            raise ValueError
        if 'enabled' in doc and not isinstance(doc['enabled'], bool):
            raise ValueError
    if key == 'deathbattle_signatures':
        if not re.fullmatch(r'(guild|dm):[1-9][0-9]*:user:[1-9][0-9]*', doc['_id']):
            raise ValueError
        moves = doc.get('moves', [])
        if not isinstance(moves, list) or len(moves) > 2 or not all(isinstance(m, str) for m in moves):
            raise ValueError
        doc['moves'] = [m.strip() for m in moves]
        if any(not m or len(m) > 60 or re.search(r'[\r\n\t]', m) for m in doc['moves']):
            raise ValueError
        user_id = int(doc['_id'].split(':')[-1])
        if doc.get('class') == 'Ninja Akatsuki':
            doc['class'] = AKATSUKI_CLASS
        if doc.get('class') is not None and doc['class'] not in available_classes(user_id):
            raise ValueError
        if doc.get('cv', 0) < 0 or (doc.get('battle_title') is not None and doc['battle_title'] not in HONORS):
            raise ValueError
    if key in ('deathbattle_history', 'deathbattle_champions'):
        if not integer(doc['_id']) or doc['_id'] <= 0:
            raise ValueError
    if key == 'deathbattle_history':
        for side in ('winner', 'loser'):
            if not doc[side]['key'] or not doc[side]['name']:
                raise ValueError
        if not doc['scope'] or not doc['finished_at']:
            raise ValueError


def santa_summary(event):
    guild, edition = event['_id'].split(':', 1)
    status = 'Sorteado' if 'pairs' in event else 'Abierto' if 'open_for' in event else 'Cerrado'
    return dict(guild_id=guild, edition=edition, status=status,
                inscritos=len(event['players']), enviados=len(event.get('sent', [])))


def add_participant(col, key, guild, uid):
    if not isinstance(uid, str) or not valid_member_id(uid):
        return 'Ingresa un ID de Discord válido.', 400
    token = os.getenv('DISCORD_TOKEN')
    if not token:
        return 'Configura DISCORD_TOKEN para verificar al usuario.', 503
    req = urllib.request.Request(
        f'https://discord.com/api/v10/guilds/{guild}/members/{uid}',
        headers={'Authorization': 'Bot ' + token, 'User-Agent': 'DiscordBot (https://discord.com, 1.0)'})
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            member = json.load(response)
        user = member['user']
        name = member.get('nick') or user.get('global_name') or user['username']
        if user.get('bot'):
            return 'No se puede inscribir a un bot.', 400
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return 'No se encontró ese usuario en el servidor.', 400
        return 'Discord no pudo verificar al usuario. Inténtalo de nuevo.', 503
    except (OSError, ValueError, KeyError, TypeError):
        return 'No se pudo consultar Discord. Inténtalo de nuevo.', 503

    event = col.find_one_and_update(
        {'_id': key, 'open_for': guild, 'pairs': {'$exists': False},
         'players': {'$nin': [uid, int(uid)]}},
        {'$addToSet': {'players': int(uid)}, '$set': {f'participant_names.{uid}': name}})
    if not event:
        return 'El usuario ya está inscrito o la edición dejó de estar abierta.', 409
    return jsonify(id=uid, name=name)


def change_santa(col, action, doc):
    guild = doc.get('guild_id')
    name = doc.get('edition')
    if not isinstance(guild, str) or not re.fullmatch('[1-9][0-9]{0,19}', guild):
        return 'Ingresa el ID numérico del servidor.', 400
    if not isinstance(name, str) or not re.fullmatch(r'[\w-]{1,40}', name):
        return 'Usa hasta 40 letras, números, guiones o guiones bajos.', 400
    edition = name.casefold()
    key = f'{guild}:{edition}'
    if action == 'join':
        return add_participant(col, key, guild, doc.get('user_id'))
    col.create_index('open_for', unique=True, sparse=True)
    try:
        if action == 'create':
            col.insert_one(dict(_id=key, guild_id=guild, edition=edition, open_for=guild, opened_at=datetime.now(timezone.utc), players=[]))
        elif action in ('close', 'open'):
            closing = action == 'close'
            guard = {'_id': key, 'pairs': {'$exists': False},
                     'open_for': guild if closing else {'$exists': False}}
            update = {'$unset': {'open_for': ''}} if closing else {
                '$set': {'open_for': guild, 'guild_id': guild, 'edition': edition,
                         'opened_at': datetime.now(timezone.utc)}}
            if not col.update_one(guard, update).modified_count:
                return 'El estado cambió. Actualiza la lista.', 409
        else:
            return 'Acción no válida.', 400
    except DuplicateKeyError:
        return 'La edición ya existe o hay otro sorteo abierto en este servidor.', 409
    return '', 204


def create_app(db):
    app = Flask(__name__)
    app.config['MAX_CONTENT_LENGTH'] = 2_000_000
    token = secrets.token_urlsafe()

    # Share lookups across pages, but never cache editable records.
    names_lock = Lock()
    fighters = users = discord = None
    expires = 0

    def invalidate_names():
        nonlocal expires
        with names_lock:
            expires = 0

    def lookup_names(profiles=False):
        nonlocal fighters, users, discord, expires
        with names_lock:
            if time.monotonic() >= expires:
                discord = {str(r['id']): r['discord_name'] for r in db.members.find(
                    {}, {'_id': 0, 'id': 1, 'discord_name': 1})
                    if r.get('id') and r.get('discord_name')}
                fighters = battle_names(db, discord)
                users = None
                expires = time.monotonic() + 30
            if profiles:
                return fighters
            if users is None:
                users = user_names(db, fighters, discord)
            return users

    @app.before_request
    def protect():
        if request.host_url.rstrip('/') != BASE:
            abort(403)
        if request.method == 'POST' and (request.headers.get('Origin') != BASE
                or request.headers.get('X-Admin') != token or not request.is_json):
            abort(403)

    @app.after_request
    def headers(response):
        response.headers.update({'Cache-Control': 'no-store', 'Content-Security-Policy':
            "default-src 'self'; img-src 'self' https://cdn.discordapp.com; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"})
        return response

    @app.errorhandler(PyMongoError)
    def failure(error):
        if isinstance(error, DuplicateKeyError):
            return 'Ya existe esa clave.', 409
        return 'Error de MongoDB. Comprueba la conexión y los permisos antes de reintentar.', 503

    @app.get('/')
    def index():
        return render_template('index.html', sections=SECTIONS, token=token)

    retry_at = 0

    sync_lock = Lock()
    progress = dict(running=False, total=0, saved=0, missing=0, failed=0, error=None)

    def sync_ids():
        sources = {**USER_FIELDS, 'secret_santa': ('players',),
                   'deathbattle_signatures': ('_id',),
                   'deathbattle_history': ('winner.key', 'loser.key')}
        ids = set()
        for key, fields in sources.items():
            rows = db[key].find({}, dict.fromkeys(fields, 1))
            ids.update(uid for uid in player_ids(key, rows) if valid_member_id(uid))
        # Prioritize unfinished profiles if the server was restarted mid-sync.
        previous = {str(r['id']): r['discord_synced_at'] for r in db.members.find(
            {'discord_synced_at': {'$type': 'date'}}, {'id': 1, 'discord_synced_at': 1})
            if 'id' in r}
        return sorted(ids, key=lambda uid: (uid in previous, previous.get(uid), uid))

    def run_sync():
        error = None
        try:
            ids = sync_ids()
            with sync_lock:
                progress['total'] = len(ids)
            for uid in ids:
                failures = 0
                while True:
                    profile, code = fetch_profile(uid)
                    if code == 429:
                        time.sleep(profile['retry'])
                        continue
                    if code == 503 and failures < 2:
                        failures += 1
                        time.sleep(failures * 2)
                        continue
                    break
                if code == 401:
                    error = 'Discord rechazó el acceso. Revisa DISCORD_TOKEN.'
                    break
                if code == 200:
                    save_profile(uid, profile)
                field = {200: 'saved', 404: 'missing'}.get(code, 'failed')
                with sync_lock:
                    progress[field] += 1
        except Exception:
            app.logger.exception('Error al sincronizar perfiles de Discord')
            error = 'Sincronización interrumpida. Revisa el registro del panel.'
        finally:
            with sync_lock:
                progress.update(running=False, error=error)

    @app.route('/discord/sync', methods=['GET', 'POST'])
    def sync_players():
        with sync_lock:
            if request.method == 'POST' and not progress['running']:
                if not os.getenv('DISCORD_TOKEN'):
                    return 'Falta DISCORD_TOKEN en el entorno o en .env.', 503
                progress.update(running=True, total=0, saved=0, missing=0, failed=0, error=None)
                try:
                    Thread(target=run_sync, name='discord-sync', daemon=True).start()
                except RuntimeError:
                    progress['running'] = False
                    raise
            return jsonify(progress), 202 if request.method == 'POST' else 200

    @app.route('/discord/users/<uid>', methods=['GET', 'POST'])
    def discord_user(uid):
        if request.headers.get('X-Admin') != token:
            abort(403)
        if not valid_member_id(uid):
            abort(400)
        profile, code = fetch_profile(uid)
        if code == 200 and request.method == 'POST':
            save_profile(uid, profile)
        return jsonify(profile), code

    def fetch_profile(uid):
        nonlocal retry_at
        bot = os.getenv('DISCORD_TOKEN')
        if not bot:
            return {}, 503
        remaining = retry_at - time.monotonic()
        if remaining > 0:
            return {'retry': remaining}, 429
        req = urllib.request.Request(f'https://discord.com/api/v10/users/{uid}',
            headers={'Authorization': 'Bot ' + bot, 'User-Agent': 'DiscordBot (https://discord.com, 1.0)'})
        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                user = json.load(response)
                headers = getattr(response, 'headers', {})
                if headers.get('X-RateLimit-Remaining') == '0':
                    retry_at = time.monotonic() + float(headers.get('X-RateLimit-Reset-After', 0))
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                delay = max(1, float(exc.headers.get('Retry-After', 5)))
                retry_at = time.monotonic() + delay
                return {'retry': delay}, 429
            elif exc.code in (401, 403):
                return {}, 401
            return {}, 404 if exc.code == 404 else 503
        except (OSError, ValueError):
            return {}, 503
        avatar = user.get('avatar')
        if avatar:
            path = f'avatars/{uid}/{avatar}.png?size=64'
        else:
            tag = int(user.get('discriminator') or 0)
            index = tag % 5 if tag else (int(uid) >> 22) % 6
            path = f'embed/avatars/{index}.png'
        profile = dict(name=user.get('global_name') or user['username'],
                       avatar='https://cdn.discordapp.com/' + path)
        return profile, 200

    def save_profile(uid, profile):
        db.members.update_one({'id': int(uid)}, {
            '$set': {'discord_name': profile['name'], 'avatar_url': profile['avatar'],
                     'discord_synced_at': datetime.now(timezone.utc)},
            '$setOnInsert': {'karma': 0, 'description': ''},
        }, upsert=True)
        invalidate_names()

    @app.get('/guilds')
    def guilds():
        token = os.getenv('DISCORD_TOKEN')
        if not token:
            return jsonify([]), 503
        req = urllib.request.Request(
            'https://discord.com/api/v10/users/@me/guilds?limit=200',
            headers={'Authorization': 'Bot ' + token, 'User-Agent': 'DiscordBot (https://discord.com, 1.0)'})
        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                return jsonify([{'id': g['id'], 'name': g['name']} for g in json.load(response)])
        except (OSError, ValueError):
            return jsonify([]), 503

    @app.get('/data/<key>')
    def listing(key):
        if key not in SECTIONS:
            abort(404)
        _, columns, template = SECTIONS[key]
        page = max(0, request.args.get('page', 0, type=int))
        term = request.args.get('q', '').strip()[:100]
        query = search(term, columns)
        if request.args.get('refresh') == '1':
            invalidate_names()
        options = profile_options(lookup_names(profiles=True)) if key == 'deathbattle_signatures' else None
        if options and term:
            matches = [k for k, name in options['names'].items() if term.casefold() in name.casefold()]
            query['$or'].append({'_id': {'$in': matches}})
        user_fields = USER_FIELDS.get(key, ())
        if user_fields and term:
            names, scoped = lookup_names()
            matches = [int(uid) for uid, name in names.items()
                       if term.casefold() in str(name).casefold() and uid.isdecimal() and int(uid) < 2**63]
            query['$or'].extend({field: {'$in': matches}} for field in user_fields)
            if key == 'deathbattle_champions':
                query['$or'].extend({'_id': int(guild), 'user_id': int(uid)}
                                    for (guild, uid), name in scoped.items()
                                    if term.casefold() in str(name).casefold()
                                    and max(int(guild), int(uid)) < 2**63)

        def serialize(doc):
            if key == 'secret_santa':
                summary = santa_summary(doc)
                guild = summary['guild_id']
                fallback = doc.get('participant_names', {})
                participants = [dict(id=uid, name=scoped.get((guild, uid)) or names.get(uid) or fallback.get(uid))
                                for uid in map(str, doc['players'])]
                return dict(raw=encode(summary), version=version(summary), participants=participants)
            users = {}
            for field in user_fields:
                uid = str(doc.get(field))
                name = names.get(uid)
                if key == 'deathbattle_champions':
                    name = scoped.get((str(doc['_id']), uid), name)
                elif key in ('members', 'uncles'):
                    name = doc.get('name') or name
                users[field] = name or 'Sin nombre'
            return dict(raw=encode(doc), version=version(doc), users=users)

        sort = request.args.get('sort')
        if sort not in columns.split():
            sort = '_id'
        order = 1 if request.args.get('asc') else -1
        sorts = [(sort, order)] + ([] if sort == '_id' else [('_id', 1)])
        size = 20
        offset = page * size
        rows = list(db[key].find(query).sort(sorts).skip(offset).limit(size))
        if rows and (key == 'secret_santa' or (user_fields and not term)):
            if key in ('members', 'uncles') and all(row.get('name') for row in rows):
                names, scoped = {}, {}
            else:
                names, scoped = lookup_names()
        if len(rows) < size and (rows or page == 0):
            total = offset + len(rows)
        else:
            total = db[key].count_documents(query)
        template = {k: datetime.now(timezone.utc) if isinstance(v, datetime) else v for k, v in template.items()}
        ids = {int(uid) for uid in player_ids(key, rows) if valid_member_id(uid)}
        members = rows if key == 'members' else db.members.find(
            {'id': {'$in': list(ids)}}, {'_id': 0, 'id': 1, 'avatar_url': 1})
        avatars = {str(r['id']): r['avatar_url'] for r in members if r.get('avatar_url')} if ids else {}
        return jsonify(total=total, columns=columns.split(), profiles=options, avatars=avatars,
                       template=encode(template), rows=[serialize(d) for d in rows])

    def saved(key):
        if key in ('members', 'uncles', 'deathbattle_history', 'deathbattle_signatures'):
            invalidate_names()
        return '', 204

    @app.post('/data/<key>')
    def change(key):
        if key not in SECTIONS:
            abort(404)
        body = request.get_json()
        try:
            action = body['action']
            doc = json_util.loads(body['raw'])
            if not isinstance(doc, dict) or not doc:
                raise ValueError
            validate(doc)
            BSON.encode(doc)
            if '_id' in doc and type(doc['_id']) in (dict, list, bool, type(None)):
                raise ValueError
            col = db[key]
            if key == 'secret_santa':
                return change_santa(col, action, doc)
            if action != 'delete':
                check_record(key, doc)
            if action == 'create':
                if key == 'deathbattle_signatures':
                    doc['class_revision'] = int(bool(doc.get('class')))
                fields = {'members':['id'], 'inv':['id'], 'intros':['id'], 'uncles':['id'],
                          'actions':['author','user']}.get(key, [])
                if key == 'settings' and 'name' in doc:
                    fields = ['name']
                if fields and col.find_one({f: {'$eq': doc[f]} for f in fields}):
                    return 'Ya existe ese registro.', 409
                col.insert_one(doc)
                return saved(key)
            if action not in ('edit', 'delete'):
                raise ValueError
            old = col.find_one({'_id': {'$eq': doc['_id']}})
            if old and version(old) == body['version']:
                guard = {'_id': old['_id'], '$expr': {'$eq': ['$$ROOT', {'$literal': old}]}}
                if action == 'delete':
                    if col.delete_one(guard).deleted_count:
                        return saved(key)
                if action == 'edit' and key == 'deathbattle_signatures':
                    doc.pop('class_revision', None)
                    if old.get('class') != doc.get('class'):
                        doc['class_revision'] = old.get('class_revision', 0) + 1
                    elif 'class_revision' in old:
                        doc['class_revision'] = old['class_revision']
                if action == 'edit' and col.replace_one(guard, doc).matched_count:
                    return saved(key)
            return 'El registro cambió o ya no existe. Cierra y actualiza la lista.', 409
        except (ValueError, KeyError, TypeError, OverflowError, BSONError, RecursionError):
            return 'Revisa el JSON, los tipos y los identificadores requeridos.', 400

    return app


if __name__ == '__main__':
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    if not os.getenv('MONGO_URL'):
        raise SystemExit('Falta MONGO_URL en .env')
    client = MongoClient(os.environ['MONGO_URL'], serverSelectionTimeoutMS=6000)
    print(BASE, flush=True)
    serve(create_app(client.bot), host='127.0.0.1', port=8787)
