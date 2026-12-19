"""Informe de solo lectura de Death Battle. Ejecutar desde la raíz del repo."""
import math
import os
from collections import Counter, defaultdict
from pathlib import Path


def tail(n, k):
    """P(X >= k) para una ventaja máxima de un punto porcentual."""
    if k <= 0.51 * n:
        return 1.0
    term = math.exp(math.lgamma(n + 1) - math.lgamma(k + 1)
                    - math.lgamma(n - k + 1) + k * math.log(.51)
                    + (n - k) * math.log(.49))
    total = term
    for i in range(k, n):
        term *= (n - i) / (i + 1) * 51 / 49
        total += term
        if term < total * 1e-14:
            break
    return total


def rows(fights):
    names, stats = {}, defaultdict(Counter)
    rivals = defaultdict(Counter)
    for fight in fights:  # orden ascendente para conservar el último apodo
        w, l = (fight.get(side) or {} for side in ('winner', 'loser'))
        for player, other, result in [(w, l, 'V'), (l, w, 'D')]:
            key = player.get('key') or ''
            if not key.startswith('user:'):
                continue
            uid = (fight.get('scope', '?'), key)
            names[uid] = player.get('name') or key
            stats[uid]['total'] += 1
            stats[uid]['wins'] += result == 'V'
            if fight.get('xp_day') and (other.get('key') or '').startswith('user:') and key != other['key']:
                stats[uid][result] += 1
                rivals[uid][other['key']] += 1

    tests = sum(bool(s['V'] + s['D']) for s in stats.values())
    for uid, s in sorted(stats.items(), key=lambda item: (
            item[0][0], -item[1]['wins'] / item[1]['total'])):
        v, d = s['V'], s['D']
        n = v + d
        base = (uid[0], f"{names[uid]} ({uid[1][-4:]})",
                f"{s['wins']/s['total']:.1%} ({s['wins']}/{s['total']})")
        if not n:
            yield (*base, 'Sin duelos elegibles', '0', '', '', 'Sin datos')
            continue
        rival, count = rivals[uid].most_common(1)[0]
        p = min(1., 2 * tests * tail(n, max(v, d)))
        decision = 'mantener'
        if p < .05:
            decision = 'revisar nerf' if v > d else 'revisar buff'
        yield (*base, f'{v/n:.1%} ({v}/{d})', str(len(rivals[uid])),
               f'{names[(uid[0], rival)]} ({count/n:.0%})', f'{p:.3g}', decision)


def report(fights):
    print('Ámbito | Usuario | WR histórico (V/N) | WR elegible (V/D) | Rivales | Rival más frecuente | p ajustada | Revisión')
    data = list(rows(fights))
    for row in data:
        print(' | '.join(row))
    if not data:
        print('Sin peleas de cuentas identificables.')


def history():
    from dotenv import load_dotenv
    from pymongo import MongoClient
    from pymongo.errors import PyMongoError

    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    try:
        with MongoClient(os.environ['MONGO_URL'], serverSelectionTimeoutMS=8000,
                         connectTimeoutMS=5000) as client:
            fields = dict(scope=1, winner=1, loser=1, xp_day=1, _id=0)
            yield from client.bot.deathbattle_history.find({}, fields).sort('finished_at', 1)
    except PyMongoError as exc:
        raise SystemExit(f'No se pudo consultar MongoDB ({type(exc).__name__}).') from None


if __name__ == '__main__':
    report(history())
