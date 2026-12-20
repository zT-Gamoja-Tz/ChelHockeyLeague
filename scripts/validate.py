"""Pre-publish data checks. Re-reads the workbook independently and compares it with the built data file.

Usage: python3 scripts/validate.py <workbook.xlsx> <data.json> [admin.json]
Exit code 1 if any ERROR. WARNINGs are things for the admin to rule on; they don't block publishing.
"""
import json, sys, re, collections, difflib, os
import openpyxl

xlsx, dj = sys.argv[1], sys.argv[2]
adminp = sys.argv[3] if len(sys.argv) > 3 else os.path.join(os.path.dirname(__file__), '..', 'data', 'admin.json')
admin = json.load(open(adminp))
wb = openpyxl.load_workbook(xlsx, data_only=True)
D = json.load(open(dj))
E, W = [], []
def err(m): E.append(m)
def warn(m): W.append(m)
c = lambda v: str(v).strip() if v is not None else ''
low = lambda s: c(s).lower()
VOID = set(admin.get('void_games', [])); WO = admin.get('week_override', {})
DISP = {k.lower(): v for k, v in (admin.get('display_names') or {}).items()}
disp = lambda t: DISP.get(low(t), c(t))
OK_STAGES = {'', 'Semifinal', 'Final', 'Consolation SF', '5th Place', '3rd Place', '7th Place'}

# ---- 1. Results: every sheet row is in the data with the same score, stage and week ----
sheet_res = {}
for i, r in enumerate(wb['Results'].iter_rows(min_row=5, values_only=True), start=5):
    if not r[0]: continue
    gid = c(r[0])
    if gid in sheet_res: err(f'Results row {i}: duplicate game ID {gid}')
    m = re.fullmatch(r'S(\d+)-(W|PO)(\d+)-G(\d+)', gid)
    if not m: err(f'Results row {i}: game ID "{gid}" is not S#-W#-G# or S#-PO#-G#'); continue
    if c(r[1]) != 'S' + m.group(1): err(f'{gid}: Season column says {c(r[1])}')
    wk = int(float(r[2] or 0))
    if wk != int(m.group(3)) and gid not in WO: err(f'{gid}: Week column is {wk} but the ID says week {m.group(3)} (fix the row or add a week_override ruling)')
    stg = c(r[11]) if len(r) > 11 else ''
    if stg not in OK_STAGES: err(f'{gid}: Stage "{stg}" is not one of the sheet dropdown values')
    if (m.group(2) == 'PO') != bool(stg): err(f'{gid}: ID and Stage disagree (playoff ID needs a Stage, regular ID must have none)')
    if r[4] is None or r[6] is None: err(f'{gid}: score missing'); continue
    if int(r[4]) == int(r[6]): err(f'{gid}: tied score {int(r[4])}-{int(r[6])}')
    if c(r[7]) not in ('REG', 'OT', 'SO', 'DNF', ''): warn(f'{gid}: unusual decision "{c(r[7])}"')
    sheet_res[gid] = dict(s=c(r[1]), w=int(WO.get(gid, wk)), home=disp(r[3]), away=disp(r[5]), hs=int(r[4]), as_=int(r[6]), stage=stg or 'Regular')
data_res = {r['id']: r for r in D['results']}
for gid, g in sheet_res.items():
    if gid in VOID:
        if gid in data_res: err(f'{gid} is void but appears on the site')
        continue
    d = data_res.get(gid)
    if not d: err(f'{gid} is in the sheet but missing from the site data'); continue
    for k in ('s', 'w', 'home', 'away', 'hs', 'as_', 'stage'):
        if d[k] != g[k]: err(f'{gid}: {k} is {g[k]!r} in the sheet but {d[k]!r} on the site')
for gid in data_res:
    if gid not in sheet_res: err(f'{gid} is on the site but not in the sheet')
for v in VOID:
    if v not in sheet_res: warn(f'void_games lists {v}, which is not in the sheet')

# ---- 2. Stat rows: every played game has both teams' skaters and goalies; no orphan rows ----
rows = collections.defaultdict(lambda: collections.defaultdict(lambda: dict(sk=0, gk=0, goals=0)))
for name, ti, gcol in (('Skaters', 14, 3), ('Goalies', 6, None)):
    for i, r in enumerate(wb[name].iter_rows(min_row=5, values_only=True), start=5):
        if not r[0] or not c(r[1]): continue
        gid = c(r[0])
        if gid not in sheet_res: err(f'{name} row {i}: game {gid} ({c(r[1])}) is not in Results'); continue
        g = sheet_res[gid]; t = disp(r[ti])
        if t not in (g['home'], g['away']) and low(t) != 'free agent' and g['s'] == D['current']:
            err(f'{name} row {i}: {c(r[1])} is logged for {t}, who did not play in {gid}')
        x = rows[gid][t]
        if name == 'Skaters': x['sk'] += 1; x['goals'] += int(float(r[3] or 0))
        else:
            x['gk'] += 1
            if r[2] is not None and r[3] is not None and float(r[2]) > float(r[3]): err(f'Goalies row {i}: {c(r[1])} has more saves than shots in {gid}')
for gid, g in sheet_res.items():
    if gid in VOID or g['s'] != D['current']: continue   # past seasons are frozen; their known gaps are not re-flagged
    forfeit = g['hs'] + g['as_'] == 1 and not rows.get(gid)
    if forfeit: continue
    for t, score in ((g['home'], g['hs']), (g['away'], g['as_'])):
        x = rows[gid].get(t, dict(sk=0, gk=0, goals=0))
        if x['sk'] == 0: err(f'{gid}: no skater rows for {t}')
        elif x['sk'] < 3: warn(f'{gid}: only {x["sk"]} skater rows for {t}')
        if x['gk'] == 0: warn(f'{gid}: no goalie row for {t}')
        if x['sk'] and x['goals'] != score: warn(f'{gid}: {t} skater goals add up to {x["goals"]} but the score says {score}')

# ---- 3. Standings recomputed from scratch ----
cur = D['current']
for s, table in D['standings'].items():
    t = collections.defaultdict(lambda: [0, 0, 0, 0, 0, 0])  # gp w l otl pts gd
    for gid, g in sheet_res.items():
        if gid in VOID or g['s'] != s or g['stage'] != 'Regular': continue
        hw = g['hs'] > g['as_']; win, lose = (g['home'], g['away']) if hw else (g['away'], g['home'])
        dec = c(next(r[7] for r in wb['Results'].iter_rows(min_row=5, values_only=True) if c(r[0]) == gid))
        for tm in (win, lose): t[tm][0] += 1
        t[win][1] += 1; t[win][4] += 2
        if dec in ('OT', 'SO'): t[lose][3] += 1; t[lose][4] += 1
        else: t[lose][2] += 1
        t[g['home']][5] += g['hs'] - g['as_']; t[g['away']][5] += g['as_'] - g['hs']
    for r in table:
        x = t.get(r['team'], [0] * 6)
        if [r['gp'], r['w'], r['l'], r['otl'], r['pts'], r['gd']] != x:
            err(f'{s} standings: {r["team"]} shows GP{r["gp"]} W{r["w"]} L{r["l"]} OTL{r["otl"]} PTS{r["pts"]} GD{r["gd"]}, sheet gives {x}')
    missing = set(t) - {r['team'] for r in table}
    if missing: err(f'{s} standings missing teams: {sorted(missing)}')
    order = sorted(table, key=lambda r: (-r['pts'], -r['w'], -r['gd'], r['team'].lower()))
    if [r['team'] for r in order] != [r['team'] for r in table]: err(f'{s} standings are not sorted PTS, W, GD')

# ---- 4. Teams: one spelling per team, schedule sanity ----
names = collections.defaultdict(set)
for g in sheet_res.values():
    for t in (g['home'], g['away']): names[re.sub(r'[^a-z0-9]', '', t.lower())].add(t)
for k, v in names.items():
    if len(v) > 1: err(f'Team spelled more than one way: {sorted(v)} (add a display_names entry)')
games_wk = collections.Counter()
opps = collections.defaultdict(set)
for g in sheet_res.values():
    if g['s'] == cur and g['stage'] == 'Regular' and g.get('home'):
        games_wk[(g['home'], g['w'])] += 1; games_wk[(g['away'], g['w'])] += 1
        opps[g['home']].add(g['away']); opps[g['away']].add(g['home'])
last_reg = max((w for (_, w) in games_wk), default=0)
for (t, w), n in sorted(games_wk.items()):
    if w == last_reg and n % 2: warn(f'{cur} week {w}: {t} has {n} games logged, an odd number (a two-game series is incomplete)')

# ---- 5. Fixtures vs results ----
for f in D['fixtures']:
    if f['s'] != cur: continue
    n = sum(1 for g in sheet_res.values() if g['s'] == f['s'] and g['w'] == f['w'] and g['stage'] == 'Regular' and {g['home'], g['away']} == {f['home'], f['away']})
    if n > f.get('games', 2): err(f'Fixture {f["home"]} v {f["away"]} (week {f["w"]}) has {n} games, more than scheduled')
fx_pairs = {(f['s'], f['w'], frozenset((f['home'], f['away']))) for f in D['fixtures']}
for gid, g in sheet_res.items():
    if g['s'] == cur and g['stage'] == 'Regular' and any(f['s'] == g['s'] and f['w'] == g['w'] for f in D['fixtures']) and (g['s'], g['w'], frozenset((g['home'], g['away']))) not in fx_pairs and gid not in VOID:
        warn(f'{gid}: {g["home"]} v {g["away"]} in week {g["w"]} is not on the fixture list')

# ---- 6. Playoffs ----
for s, po in (D.get('playoffs') or {}).items():
    if po['unmatched']: err(f'{s} playoff games that fit no bracket series: {po["unmatched"]} (check Stage and teams against the seeds)')
    for sr in po['winners'] + po['losers']:
        if sr['g'] > 3: err(f'{s} {sr["label"]}: {sr["g"]} games in a best-of-3')
        if sr['done'] and sr['g'] == 3 and min(sr['wa'], sr['wb']) != 1: err(f'{s} {sr["label"]}: a game was played after the series was decided')
        for gid in sr['games']:
            if sheet_res[gid]['stage'] not in sr['stages']:
                err(f'{gid}: Stage is "{sheet_res[gid]["stage"]}" but the game belongs to {sr["label"]} (expected {" / ".join(sr["stages"])})')
    for side in ('winners', 'losers'):
        b = po[side]
        if len(b) == 3 and b[0]['done'] and b[1]['done']:
            if {b[2]['a'], b[2]['b']} != {b[0]['winner'], b[1]['winner']}: err(f'{s} {side} final is not the two semi-final winners')

# ---- 7. Ratings / power ranking are up to date ----
rw = D['rating_week']
P = {p['name']: p for p in D['players']}
lastrows = collections.defaultdict(set)
for gid, g in sheet_res.items():
    if (g['s'], g['w']) == (rw['s'], rw['w']): lastrows[gid]
latest_s = max((g for g in sheet_res.values() if g['s'] == cur), key=lambda g: g['w'], default=None)
if latest_s and (rw['s'], rw['w']) != (cur, latest_s['w']) and any(gid for gid, g in sheet_res.items() if g['s'] == cur and g['w'] == latest_s['w'] and rows.get(gid)):
    err(f'Ratings stop at {rw["s"]} week {rw["w"]} but stats exist for week {latest_s["w"]}')
for p in D['players']:
    if p['rating'] is None or not p['hist']: continue
    played_last = any(g['s'] == rw['s'] and g['w'] == rw['w'] and ((g['pos'] == 'G') == (p['grp'] == 'G')) for g in p['games'])
    if played_last and (p['hist'][-1]['s'], p['hist'][-1]['w']) != (rw['s'], rw['w']):
        err(f'{p["name"]} played in {rw["s"]} {rw["label"]} but their rating history stops at {p["hist"][-1]["s"]} W{p["hist"][-1]["w"]}')
    if p['hist'][-1]['r'] != None and abs(p['hist'][-1]['r'] - (p['srating'] if p['grp'] != 'G' else p['grating'])) > 8:
        warn(f'{p["name"]}: shown rating {p["rating"]} is far from the engine rating {p["hist"][-1]["r"]}')
    for h in p['hist']:
        if not h.get('admin') and h.get('note') != 'Base rating set' and not (-5 <= h['d'] <= 3):
            err(f'{p["name"]}: weekly change {h["d"]:+d} in {h["s"]} W{h["w"]} is outside -5..+3')
top = sorted([p for p in D['players'] if p['rating'] is not None], key=lambda p: (-p['rating'], p['name'].lower()))[:len(D['power'])]
if [p['name'] for p in top] != [x['name'] for x in D['power']]: err('Power ranking does not match the top ratings')

# ---- 8. Profiles: team and jersey from the Players tab ----
ws = wb['Players']; H = {low(x.value): i for i, x in enumerate(ws[4]) if x.value}
jc = H.get('jersey #')
by_team = collections.defaultdict(dict)
for i, r in enumerate(ws.iter_rows(min_row=5, values_only=True), start=5):
    if not r or not c(r[0]): continue
    name = c(r[0]); team = disp(r[H.get('team', 1)]) or 'Free Agent'
    p = next((x for k, x in P.items() if k.lower() == name.lower()), None)
    if not p: err(f'Players row {i}: {name} has no profile on the site'); continue
    if p['team'] != team: err(f'{name}: Players tab says {team}, profile says {p["team"]}')
    if jc is not None and isinstance(r[jc], (int, float)):
        n = int(r[jc])
        if not 1 <= n <= 99: err(f'Players row {i}: {name} jersey #{n} is outside 1-99')
        if p.get('jersey') != n: err(f'{name}: Players tab jersey #{n}, profile shows #{p.get("jersey")}')
        if team != 'Free Agent':
            if n in by_team[team]: warn(f'{team}: jersey #{n} used by both {by_team[team][n]} and {name}')
            by_team[team][n] = name
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tagmatch
names_known = list(P)
for m in D.get('matched', []): warn(f'Sign-up "{m["typed"]}" matched to existing player {m["player"]} (add to admin.json not_same if wrong)')
if 'Draft Entries' in wb.sheetnames:
    for r in wb['Draft Entries'].iter_rows(min_row=2, values_only=True):
        if not r or not c(r[2]): continue
        tag = c(r[2])
        if tagmatch.match(tag, names_known, admin.get('aliases'), admin.get('not_same', [])): continue
        close = difflib.get_close_matches(tag.lower(), [n.lower() for n in names_known], n=1, cutoff=0.8)
        if close: warn(f'Draft entry "{tag}" is near "{next(n for n in names_known if n.lower() == close[0])}" but not close enough to auto-match: add an alias if it is the same player')

# ---- 9. Draft pool and next season ----
ds = D['draft']['season']
_m = lambda t: low(tagmatch.match(t, list(P), admin.get('aliases'), admin.get('not_same', [])) or t)
entries = {_m(r[2]) for r in (wb['Draft Entries'].iter_rows(min_row=2, values_only=True) if 'Draft Entries' in wb.sheetnames else [])
           if r and c(r[2]) and c(r[9]) == ds and c(r[1]) in ('Player', 'GM')}
taken = {low(p['player']) for p in D['draft']['picks'] if p['player']}
if len(D['pool']) != len(entries - taken): err(f'Draft pool shows {len(D["pool"])} players, sign-ups give {len(entries - taken)}')
if D.get('next'):
    gm = {c(r[7]) for r in wb['Draft Entries'].iter_rows(min_row=2, values_only=True) if r and c(r[1]) == 'GM' and c(r[9]) == D['next']['s'] and c(r[7])}
    if {disp(t) for t in gm} != set(D['next']['teams']): err(f'{D["next"]["s"]} registered teams {sorted(gm)} do not match the site {D["next"]["teams"]}')

# ---- 10. Leaders match the per-player totals ----
for scope, L in D['leaders'].items():
    if L['P']:
        best = L['P'][0]
        p = P[best['name']]
        src = p['career'] if scope == 'ALL' else (p['seasons'][scope[:-3]]['po'] if scope.endswith('-PO') else p['seasons'][scope])
        if src['sk'].get('p') != best['v']: err(f'Leaders {scope}: {best["name"]} shows {best["v"]} points, profile has {src["sk"].get("p")}')

print(f'CHECK {dj}: {len(E)} error(s), {len(W)} warning(s)')
for m in E: print('  ERROR  ', m)
for m in W: print('  WARNING', m)
sys.exit(1 if E else 0)
