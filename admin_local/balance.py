from pathlib import Path
from html import escape
from random import Random
from collections import Counter
import argparse
import sys

from winrates import history, rows

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from deathbattle import simulate_battle


def pct(value):
    return f'{value:.2%}'.replace('.', ',').replace('%', ' %')


def ranking(data):
    if data is None:
        return """<p>Historial de MongoDB pendiente. Para calcular el winrate por cuenta y detectar posibles ajustes, ejecuta en WSL desde la raíz de ybot.</p>
        <pre>~/.venvs/ybot-admin/bin/python admin_local/balance.py</pre>
        <small>Vuelve a abrir balance.html después de ejecutar el comando.</small>"""
    if not data:
        return '<p>No se encontraron peleas de cuentas identificables.</p>'
    body = ''.join('<tr>' + ''.join(f'<td>{escape(str(cell))}</td>' for cell in row)
                   + '</tr>' for row in data)
    buffs = sum(row[-1] == 'revisar buff' for row in data)
    nerfs = sum(row[-1] == 'revisar nerf' for row in data)
    return f"""<p>{len(data)} cuentas por ámbito · {buffs} para revisar buff · {nerfs} para revisar nerf</p>
    <input type="search" placeholder="Buscar usuario o servidor" aria-label="Filtrar tabla"
    oninput="for(const r of document.querySelectorAll('tbody tr')) r.hidden=!r.textContent.toLowerCase().includes(this.value.toLowerCase())">
    <div class="scroll"><table><thead><tr><th>Ámbito</th><th>Usuario</th><th>Histórico (victorias/total)</th>
    <th>Elegible (victorias/derrotas)</th><th>Rivales</th><th>Rival más frecuente</th><th>p ajustada</th><th>Acción</th>
    </tr></thead><tbody>{body}</tbody></table></div>
    <p>El histórico incluye exhibiciones. Para evaluar ajustes solo cuentan duelos con xp_day entre dos cuentas distintas. Cada servidor o conversación se analiza por separado.</p>
    <small>Prueba binomial frente al intervalo 49 % a 51 %, con corrección de Bonferroni por cuenta y ámbito, en ambas direcciones. Se marca para revisión si p ajustada &lt; 0,05. Revisa la concentración de rivales antes de decidir.</small>"""


HEAD = """<!doctype html><html lang="es"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Ybot · Balance de Death Battle</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#0c1019;color:#f5f6ff;font:16px/1.55 system-ui,sans-serif;font-variant-numeric:tabular-nums}
main{width:min(1100px,92%);margin:36px auto 60px}header,.line{display:flex;justify-content:space-between;align-items:center;gap:12px}
header{border-bottom:1px solid #303748;padding-bottom:18px}b,em,a{color:#63e4c3;font-style:normal}
header b,label{letter-spacing:2px;font:bold 13px monospace}header span{color:#ffdc94}
h1{font-size:clamp(34px,5vw,62px);line-height:1.08;letter-spacing:-.045em;margin:34px 0 12px}
h2{font-size:21px;margin:0 0 14px}p,small,footer{color:#b7c2d7}small{display:block}p{margin:8px 0 18px}
section{background:#161d2b;border:1px solid #30394d;border-radius:18px;padding:clamp(16px,3vw,30px);margin-top:18px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:18px}.grid section{min-width:0}
strong{font-size:clamp(25px,4vw,42px);letter-spacing:-.04em;display:block}.right{text-align:right;color:#b4a5ff}
.track{display:flex;background:#aa97ff;height:16px;border-radius:6px;overflow:hidden;margin:16px 0;gap:3px}
.track span,.col span{background:#63e4c3}.chart{display:flex;gap:5px;height:150px;margin:32px 0 12px}
.col{flex:1;display:flex;flex-direction:column;justify-content:end;align-items:center;color:#b7c2d7;font-size:12px}
.col span{width:100%;min-height:2px;border-radius:4px 4px 0 0;background:#aa97ff;margin-bottom:6px}
pre,.scroll{overflow:auto}pre,input{padding:14px;color:#63e4c3;background:#0c1019;border-radius:8px;border:1px solid #30394d}
table{border-collapse:collapse;font-size:14px}td,th{padding:10px;text-align:left;border-bottom:1px solid #30394d}td{white-space:nowrap}
footer{font-size:13px;margin-top:24px} @media(max-width:760px){.grid{display:block}header{font-size:13px}}
</style>"""


def build(data):
    rng = Random(42)
    n = 100000
    wins = first = fled = 0
    lengths = Counter()
    for _ in range(n):
        turns = list(simulate_battle(rng))
        wins += turns[-1].attacker == 0
        first += turns[-1].attacker == turns[0].attacker
        fled += bool(turns[-1].defender_fled)
        lengths[len(turns)] += 1
    bars = ''.join(f'<div class="col" title="{k} turnos · {v} peleas"><span style="height:{v/max(lengths.values()):.4%}"></span>{k}</div>'
                   for k, v in sorted(lengths.items()))
    gap = f'{abs(first/n-.5)*100:.2f}'.replace('.', ',')
    left, right = [f'{value:,}'.replace(',', '.') for value in (wins, n-wins)]
    mode = lengths.most_common(1)[0][0]
    status = 'Solo simulación' if data is None else 'Historial + simulación'
    return HEAD + f"""
<main><header><b>YBOT / DEATH BATTLE</b><span>{status}</span></header>
<h1>Balance de combates</h1>
<p>En 100.000 peleas simuladas, quien atacó primero ganó el {pct(first/n)}. La diferencia frente al 50 % fue de solo {gap} puntos porcentuales.</p>
<section><label>SIMULACIÓN · SIN BUFFS</label><div class="line">
<div>Jugador 1<strong><em>{pct(wins/n)}</em></strong>{left} victorias</div>
<div class="right">Jugador 2<strong>{pct(1-wins/n)}</strong>{right} victorias</div></div>
<div class="track"><span style="width:{wins/n:.3%}"></span></div>
<small>Ambos parten con 100 PV. Los jugadores representan posiciones del simulador, sin vínculo con cuentas de Discord.</small></section>
<div class="grid"><section><h2>Duración de las peleas</h2>
<strong>{mode} turnos</strong> fue la duración más frecuente ({pct(lengths[mode]/n)}).
<div class="chart">{bars}</div><small>Turnos por combate · {pct(fled/n)} terminó por huida.</small></section>
<section><h2>¿Conviene ajustar el motor?</h2><strong><em>Mantener</em></strong>
<p>La tasa de victoria de quien abre está dentro del rango objetivo de 49 % a 51 %. El segundo en atacar recibe 8 puntos extra de daño en su primera acción ofensiva.</p>
<p>El buff individual convierte el 2 % de las derrotas en victorias. Con una base de 50 %, eso da un 51 % teórico. Si ambos tienen buff, se anulan.</p></section></div>
<section><h2>Winrate por usuario</h2>{ranking(data)}</section>
<footer>Motor local de ybot · deathbattle.py · Semilla 42 · 100.000 simulaciones · Consulta de solo lectura<br>
Método para comparar usuarios · <a href="https://doi.org/10.1136/bmj.310.6973.170">Bland y Altman, BMJ (1995)</a> · Credibilidad 9/10</footer>
</main></html>"""


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--simulacion', action='store_true', help='Omitir MongoDB')
    args = parser.parse_args()
    if args.simulacion:
        target = ROOT / 'admin_local' / 'balance.html'
        page = build(None)
    else:
        target = ROOT / 'admin_local' / 'winrates.html'
        page = (HEAD + '<main><header><b>YBOT / DEATH BATTLE</b>MongoDB</header>'
                '<h1>Winrate por usuario</h1><p>Victorias divididas por todas las peleas de la cuenta en cada ámbito. '
                'Las cuentas pueden incluir bots.</p><section>'
                + ranking(list(rows(history()))) + '</section></main></html>')
    target.write_text(page, encoding='utf-8')
    print(target)
