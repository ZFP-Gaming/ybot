"""Logros y rivalidades derivados del historial de cada servidor o DM."""

from collections import Counter
from itertools import groupby

from deathbattle import MAX_HP

HONORS = {
    "Primera sangre": "Gana una pelea",
    "Pacifista": "Gana por huida",
    "Inmortal de milagro": "Gana con 1 PV",
    "Intocable": "Gana sin recibir daño",
    "Venganza": "Gana la revancha tras perder la pelea original",
    "Paternidad": "Gana cinco seguidas contra el mismo rival",
    "Se acabó la maldición": "Rompe cinco derrotas seguidas ante un rival",
    "Clásico del servidor": "Completa 50 peleas contra el mismo rival",
    "Veterano": "Participa en 500 peleas",
}


def unlocked(history, scope, key):
    """Recorre sólo los datos necesarios, de la pelea más antigua a la reciente."""
    query = {"scope": scope, "$or": [{"winner.key": key}, {"loser.key": key}]}
    fields = {"winner.key": 1, "loser.key": 1, "final": 1, "winner_hp": 1, "winner_max_hp": 1, "revenge": 1}
    earned = set()
    games = Counter()
    streaks = Counter()
    rows = history.find(query, fields, sort=[("finished_at", 1), ("_id", 1)])
    for total, row in enumerate(rows, 1):
        won = row["winner"]["key"] == key
        rival = row["loser" if won else "winner"]["key"]
        games[rival] += 1
        if games[rival] == 50:
            earned.add("Clásico del servidor")
        if total == 500:
            earned.add("Veterano")
        if not won:
            streaks[rival] = min(0, streaks[rival]) - 1
            continue
        earned.add("Primera sangre")
        if streaks[rival] <= -5:
            earned.add("Se acabó la maldición")
        streaks[rival] = max(0, streaks[rival]) + 1
        if streaks[rival] == 5:
            earned.add("Paternidad")
        if row.get("final") == "huida":
            earned.add("Pacifista")
        if row.get("winner_hp") == 1:
            earned.add("Inmortal de milagro")
        if row.get("winner_hp") == row.get("winner_max_hp", MAX_HP):
            earned.add("Intocable")
        if row.get("revenge"):
            earned.add("Venganza")
    return earned


def rivalry(history, scope, first, second, total):
    """Lee la racha vigente y, si acaba de cambiar, la anterior."""
    query = {"scope": scope, "$or": [
        {"winner.key": first, "loser.key": second},
        {"winner.key": second, "loser.key": first},
    ]}
    rows = history.find(query, {"winner.key": 1}, sort=[("finished_at", -1), ("_id", -1)])
    runs = groupby(row["winner"]["key"] for row in rows)
    leader, current = next(runs, (None, ()))
    wins = sum(1 for _ in current)
    lines = []
    if total == 50:
        lines.append("🏟️ ¡Clásico del servidor! 50 enfrentamientos")
    if wins >= 2:
        badge = "Paternidad" if wins >= 5 else "Racha"
        lines.append(f"🔥 {badge} de {{name}} · {wins} victorias seguidas")
    elif wins == 1:
        _, previous = next(runs, (None, ()))
        losses = sum(1 for _ in previous)
        if losses >= 5:
            lines.append(f"✨ ¡Se acabó la maldición! {{name}} rompe una racha de {losses} derrotas")
    return leader, lines
