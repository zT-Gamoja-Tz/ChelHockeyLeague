"""Renders the site against a data file and checks every page shows the data correctly. Blocks publishing on failure.

Usage: python3 scripts/smoke_test.py [site_dir]    (site_dir holds index.html + data.json; default: repo root)
"""
import sys, os, re, json, threading, http.server, functools, socketserver
from playwright.sync_api import sync_playwright

ROOT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), '..'))
D = json.load(open(os.path.join(ROOT, 'data.json')))
CUR = D['current']
FAIL = []
def fail(m): FAIL.append(m)

class Q(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass
srv = socketserver.TCPServer(('127.0.0.1', 0), functools.partial(Q, directory=ROOT))
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f'http://127.0.0.1:{port}/'

def ignorable(msg):
    return ('404' in msg or 'Failed to load resource' in msg or 'ERR_' in msg or 'net::' in msg
            or 'script.google.com' in msg or 'fonts.g' in msg or 'CORS' in msg)

with sync_playwright() as p:
    b = p.chromium.launch()
    for vw in ({'width': 1280, 'height': 900}, {'width': 390, 'height': 844}):
        ctx = b.new_context(viewport=vw)
        ctx.route('https://script.google.com/**', lambda r: r.abort())
        pg = ctx.new_page(); errs = []
        pg.on('pageerror', lambda e: errs.append('page error: ' + str(e)))
        pg.on('console', lambda m: errs.append(f'console {m.type}: {m.text}') if m.type == 'error' and not ignorable(m.text) else None)
        tag = f'[{vw["width"]}px]'
        def go(h, wait=900):
            pg.goto(BASE + '#' + h); pg.wait_for_timeout(wait)
        def text(sel):
            el = pg.query_selector(sel); return el.inner_text() if el else ''
        go('home', 2200)
        if pg.query_selector('#hfeat'): fail(f'{tag} home: "Next up" block is still on the page')
        hfx = text('#h-fx')
        po = (D.get('playoffs') or {}).get(CUR)
        if po:
            for sr in po['winners'] + po['losers']:
                if sr['done'] and sr['a'] and sr['b'] and sr['a'].upper() in hfx.upper() and sr['b'].upper() in hfx.upper() and hfx.upper().find(sr['label'].split(' · ')[0].upper()) >= 0:
                    fail(f'{tag} home upcoming shows finished series {sr["label"]}')
            pending = [] if po['projected'] else [s for s in po['winners'] + po['losers'] if s['a'] and s['b'] and not s['done']]   # projected pairings are not fixtures yet
            for s in pending[:3]:
                if s['a'].upper() not in hfx.upper(): fail(f'{tag} home upcoming is missing {s["label"]} ({s["a"]} v {s["b"]})')
        latest = max([r for r in D['results'] if r['s'] == CUR], key=lambda r: (r['w'], int(r['id'].split('-G')[-1])), default=None)
        if latest and latest['id'] not in text('#h-res'): fail(f'{tag} home latest results do not show {latest["id"]}')
        go('schedule/results')
        if latest and latest['id'] not in text('#fx-list'): fail(f'{tag} results tab does not open on the latest game {latest["id"]}')
        shown = text('#fx-list').upper()
        for r in D['results']:
            if r['id'].upper() not in shown: fail(f'{tag} results tab is missing played game {r["id"]}')
        go('schedule/schedule')
        sched = text('#sc-list').upper()
        for f in [f for f in D.get('fixtures', []) if f['s'] == CUR and f.get('date')]:
            n = sum(1 for r in D['results'] if r['s'] == CUR and r['w'] == f['w'] and {r['home'], r['away']} == {f['home'], f['away']})
            if n < f.get('games', 2) and pg.locator('#sc-list .scw', has_text=re.compile(re.escape(f['home']), re.I)).filter(has_text=re.compile(re.escape(f['away']), re.I)).count() == 0:
                fail(f"{tag} schedule is missing {f['home']} v {f['away']} (week {f['w']})")
            if n < f.get('games', 2) and f.get('code') and f['code'].upper() not in sched: fail(f"{tag} schedule does not show match code {f['code']}")
        if '· FINAL' in sched or 'SERIES WON' in sched: fail(f'{tag} schedule shows a completed series')
        if pg.locator('#sc-list .sc-l').count(): fail(f'{tag} schedule shows a played game score')
        if not pg.locator('#hero .h4-pings g').count(): fail(f'{tag} map pings are missing')
        go('standings/playoffs')
        br = text('#br') + text('#br-note')
        # until a game is played on the ice (forfeits don't count) the page keeps last season's bracket
        _on = lambda q: any(r['s'] == q and not r.get('forfeit') for r in D['results'])
        po = (D.get('playoffs') or {}).get(CUR if _on(CUR) else ([q for q in D['standings'] if _on(q)] or [CUR])[-1])
        if po:
            for s in po['winners'] + po['losers']:
                for t in (s['a'], s['b']):
                    if t and t.upper() not in br.upper(): fail(f'{tag} bracket missing {t} in {s["label"]}')
            if po['champion'] and po['champion'].upper() not in br.upper(): fail(f'{tag} bracket does not name champion {po["champion"]}')
        go('stats/power')
        rw = D['rating_week']
        if rw['label'].upper() not in text('#pw-wk').upper(): fail(f'{tag} power ranking label "{text("#pw-wk")}" does not say {rw["label"]}')
        first = text('#pw-top .prow')
        if D['power'] and D['power'][0]['name'] not in first: fail(f'{tag} power ranking #1 is not {D["power"][0]["name"]}')
        go('stats/leaders')
        if (CUR + '-PO') in D['leaders']:
            btn = pg.query_selector(f'#ld-seg button[data-k="{CUR}-PO"]')
            if not btn: fail(f'{tag} stats has no playoff option')
            else:
                btn.click(); pg.wait_for_timeout(300)
                if len(pg.query_selector_all('#ld-table tbody tr')) < 2: fail(f'{tag} playoff stats table is empty')
        go('trades/draft')
        n = len(D.get('pool') or [])
        if f'{n} ' not in text('#dp-sum'): fail(f'{tag} draft pool count "{text("#dp-sum")}" should be {n}')
        for e in (D.get('pool') or [])[:30]:
            if e['tag'] not in text('#dp-list'): fail(f'{tag} draft pool missing {e["tag"]}')
        go('standings/table')
        if D.get('next') and not pg.query_selector(f'#st-seg button[data-k="{D["next"]["s"]}"]'): fail(f'{tag} standings has no {D["next"]["s"]} tab')
        for v in ('schedule/schedule', 'stats/skaters', 'stats/goalies', 'awards/totw', 'awards/tots', 'standings/history', 'trades/trades', 'rules/book'):
            go(v, 500)
        # 6s: every season's table, bracket, games, stats and rosters
        SX = D.get('sixes')
        if SX:
            x = SX['seasons'][SX['current']]; up = lambda s: text(s).upper()
            def wide(where):
                if pg.evaluate('document.documentElement.scrollWidth>innerWidth'): fail(f'{tag} {where} is wider than the screen')
            go('home')
            for sel, rows in (('#h-table', D['standings'][CUR][:6]), ('#h-table6', x['standings'][:6])):
                for r in rows:
                    if r['team'].upper() not in up(sel): fail(f'{tag} home table {sel} missing {r["team"]}')
            wide('home')
            go('standings/table')
            for r in x['standings']:
                if r['team'].upper() not in up('#x6-table'): fail(f'{tag} 6s table missing {r["team"]}')
            if pg.evaluate("document.querySelector('#x6-table').getBoundingClientRect().top<document.querySelector('#st-table').getBoundingClientRect().bottom"): fail(f'{tag} 6s table is not below the 4s table')
            heads = pg.evaluate("['#st-table','#x6-table'].map(q=>[...document.querySelectorAll(q+' th')].map(t=>t.innerText).join('|'))")
            if x['standings'] and heads[0] != heads[1]: fail(f'{tag} 4s and 6s tables have different columns: {heads}')
            wide('standings'); go('standings/playoffs')
            if x['bracket']['champion'] and x['bracket']['champion'].upper() not in up('#x6-bnote'): fail(f'{tag} 6s champion not shown')
            for r in x['bracket']['rounds']:
                for t in r['ties']:
                    for n in (t['a'], t['b']):
                        if n and n.upper() not in up('#x6-br'): fail(f'{tag} 6s bracket missing {n}')
            go('schedule/schedule')
            for g in x['games']:
                if not (g['home'] and g['away']): continue
                if not g['done'] and g['id'].upper() not in up('#x6-fx'): fail(f'{tag} 6s schedule missing {g["id"]}')
                if g['done'] and g['id'].upper() + ' ' in up('#x6-fx').replace('\n', ' ') + ' ': fail(f'{tag} 6s schedule shows played game {g["id"]}')
            go('schedule/results'); seen = ''
            for i in range(len(pg.query_selector_all('#x6-rseg button'))):
                pg.click(f'#x6-rseg button:nth-child({i + 1})'); pg.wait_for_timeout(60); seen += up('#x6-res')
            for g in x['games']:
                if g['done'] and g['id'].upper() not in seen: fail(f'{tag} 6s results missing {g["id"]}')
            go('stats/leaders')
            n6 = sum(1 for p in D['players'] if (p.get('sixes', {}).get(x['s'], {}).get('sk') or {}).get('gp'))
            pg.click('#ld-fmt button[data-k="4s"]'); pg.wait_for_timeout(300); before = text('#ld-table')
            pg.click('#ld-fmt button[data-k="6s"]'); pg.wait_for_timeout(300)
            rows6 = len(pg.query_selector_all('#ld-table tbody tr'))
            if rows6 != max(1, n6): fail(f'{tag} stats 6s filter lists {rows6} skaters, expected {n6}')
            wide('6s stats')
            pg.click('#ld-fmt button[data-k="4s"]'); pg.wait_for_timeout(300)
            if text('#ld-table') != before: fail(f'{tag} stats do not return to 4s after filtering 6s')
            go('trades/draft')
            for t in x['teams']:
                for pl in t['players']:
                    if pl['tag'] not in text('#x6-teams'): fail(f'{tag} 6s roster missing {pl["tag"]} ({t["name"]})')
            if bool(pg.query_selector('#sf') and pg.is_visible('#sf')) != (x['open'] and not any(g['stage'] == 'Regular' for g in x['games'])): fail(f'{tag} 6s sign-up form visibility is wrong')
        # every player card and team page renders, and shows the Players-tab team and jersey
        bad = pg.evaluate("""() => { const out = [];
            const {D, openCard, closeCard} = window.CEHL;
            for (const p of D.players) { try { openCard(p.name); const t = document.querySelector('#cf').innerText;
                if (!t.includes(p.team)) out.push(p.name + ': card does not show team ' + p.team);
              } catch (e) { out.push(p.name + ': ' + e.message) } }
            closeCard(); return out }""")
        for m in bad: fail(f'{tag} player card {m}')
        for t in D['teams']:
            go('team/' + t, 300)
        for e in errs: fail(f'{tag} {e}')
        ctx.close()
    # Discord cards used by the bot
    ctx = b.new_context(viewport={'width': 1200, 'height': 675}); pg = ctx.new_page(); errs = []
    pg.on('pageerror', lambda e: errs.append(str(e)))
    cards = ['t', 'n', 'f'] + (['r/' + latest['id']] if latest else [])
    if D.get('sixes'):
        x = D['sixes']['seasons'][D['sixes']['current']]; cards += ['x/f', 'x/s', 'x/b', 'x/t'] + ['x/r/' + g['id'] for g in x['games'] if g['done']][-1:]
    for c in cards:
        pg.goto(BASE + '#card/' + c)
        try: pg.wait_for_selector('#cardroot[data-ready]', timeout=15000)
        except Exception: fail(f'Discord card {c} did not render')
    for e in errs: fail(f'Discord card page error: {e}')
    b.close()
srv.shutdown()
print(f'SMOKE TEST: {len(FAIL)} failure(s)')
for m in FAIL: print('  FAIL', m)
sys.exit(1 if FAIL else 0)
