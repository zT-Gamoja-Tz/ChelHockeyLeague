"""Pre-publish data checks. Re-reads the workbook independently and compares it with the built data file.

Usage: python3 scripts/validate.py <workbook.xlsx> <data.json> [admin.json]
Exit code 1 if any ERROR. WARNINGs are things for the admin to rule on; they don't block publishing.
"""
import json, sys, re, collections, difflib, os
import openpyxl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sheet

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
for i, r in enumerate(sheet.rows(wb, 'Results'), start=5):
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
    for i, r in enumerate(sheet.rows(wb, name), start=5):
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
        dec = c(next(r[7] for r in sheet.rows(wb, 'Results') if c(r[0]) == gid))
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

# ---- 4b. Every stat row carries the team the player played that game for ----
# A looked-up team follows the player's current club and rewrites old games (and ratings) after a trade, so it must be typed.
_raw = openpyxl.load_workbook(sys.argv[1])
for tab, pos in (('Skaters', 14), ('Goalies', 6)):
    if tab not in wb.sheetnames: continue
    col = sheet.columns(wb[tab], tab)[pos]; loose = []
    for n, r in enumerate(sheet.rows(wb, tab), sheet.SCHEMA[tab][0] + 1):
        gid = c(r[0]); g = sheet_res.get(gid)
        if not gid or not c(r[1]) or gid in VOID or not g: continue
        if disp(c(r[pos])).lower() not in (disp(g['home']).lower(), disp(g['away']).lower()):
            err(f'{tab} row {n}: {c(r[1])} is on "{c(r[pos])}" in {gid}, but that game was {g["home"]} v {g["away"]}')
        v = _raw[tab].cell(n, col + 1).value
        if v is not None and (not isinstance(v, str) or v.startswith('=')): loose.append(n)
    if loose: err(f'{tab}: Team is still a lookup on {len(loose)} logged row(s), e.g. row {loose[0]}. Type the team played for')

# ---- 5. Fixtures vs results ----
for f in D['fixtures']:
    if f['s'] != cur: continue
    n = sum(1 for g in sheet_res.values() if g['s'] == f['s'] and g['w'] == f['w'] and g['stage'] == 'Regular' and {g['home'], g['away']} == {f['home'], f['away']})
    if n > f.get('games', 2): err(f'Fixture {f["home"]} v {f["away"]} (week {f["w"]}) has {n} games, more than scheduled')
_sf = [r for r in sheet.rows(wb, 'Fixtures') if r and c(r[0]) == cur and r[1]]
_cf = [f for f in D['fixtures'] if f['s'] == cur]
if len(_cf) < len(_sf): err(f'{len(_sf)} fixtures in the sheet for {cur}, the site has {len(_cf)}')
_slot, _codes, _gp = set(), set(), {}
for f in _cf:
    lab = f'Fixture {f["home"]} v {f["away"]} (week {f["w"]})'
    for t in (f['home'], f['away']):
        if t not in D['teams']: err(f'{lab}: {t} is not a {cur} team')
        if f.get('date') and (f['date'], t) in _slot: err(f'{lab}: {t} is already playing on {f["date"]}')
        _slot.add((f.get('date'), t)); _gp[t] = _gp.get(t, 0) + f.get('games', 2)
    if f['home'] == f['away']: err(f'{lab}: a team cannot play itself')
    if any(x.get('date') for x in _cf) and not (f.get('date') and f.get('time')): err(f'{lab} has no date or time')
    if f.get('code'):
        if f['code'] in _codes: err(f'{lab}: match code {f["code"]} is used twice')
        _codes.add(f['code'])
if _gp and len({_gp.get(t, 0) for t in D['teams']}) > 1: warn(f'{cur} fixtures do not give every team the same number of games: {_gp}')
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
if latest_s and not rw['s'].startswith('6S') and (rw['s'], rw['w']) != (cur, latest_s['w']) and any(gid for gid, g in sheet_res.items() if g['s'] == cur and g['w'] == latest_s['w'] and rows.get(gid)):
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
by_team = collections.defaultdict(dict)
for i, r in enumerate(sheet.rows(wb, 'Players'), start=5):
    if not c(r[0]): continue
    name = c(r[0]); team = disp(r[1]) or 'Free Agent'
    p = next((x for k, x in P.items() if k.lower() == name.lower()), None)
    if not p: err(f'Players row {i}: {name} has no profile on the site'); continue
    if p['team'] != team: err(f'{name}: Players tab says {team}, profile says {p["team"]}')
    if isinstance(r[14], (int, float)):
        n = int(r[14])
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
    for r in sheet.rows(wb, 'Draft Entries'):
        if not r or not c(r[2]): continue
        tag = c(r[2])
        if tagmatch.match(tag, names_known, admin.get('aliases'), admin.get('not_same', [])): continue
        close = difflib.get_close_matches(tag.lower(), [n.lower() for n in names_known], n=1, cutoff=0.8)
        if close: warn(f'Draft entry "{tag}" is near "{next(n for n in names_known if n.lower() == close[0])}" but not close enough to auto-match: add an alias if it is the same player')

# ---- 9. Draft pool and next season ----
if D['phase'] == 'preseason':
    want = {disp(t) for t in sheet.setup_teams(wb['Setup'])} | {disp(c(r[7])) for r in sheet.rows(wb, 'Draft Entries') if r and c(r[1]) == 'GM' and c(r[9]) == D['current'] and c(r[7])}
    for label, have in (('teams', D['teams']), ('table', [r['team'] for r in D['standings'][D['current']]])) + ((('draft board', D['draft']['teams']),) if D['draft']['note'] and D['draft']['season'] == D['current'] else ()):
        if set(have) != want or len(have) != len(want): err(f"{D['current']} {label} shows {sorted(have)}, Setup and GM sign-ups give {sorted(want)}")
    gms = {disp(c(r[7])) for r in sheet.rows(wb, 'Draft Entries') if r and c(r[1]) == 'GM' and c(r[9]) == D['current'] and c(r[7])}
    for t in sorted(want - gms): warn(f"{D['current']}: {t} is in with no GM sign-up yet" + (', roster to be confirmed' if t in D.get('roster_tbc', []) else ''))
ds = D['draft']['season']
if ds != 'S1' and ds != 'S2' and not D['draft']['note']:      # snake draft from S3 (Lee, 28 Dec 2026)
    _rd = {}
    for p in D['draft']['picks']: _rd.setdefault(p['rd'], []).append(p['orig'])
    for n, order in _rd.items():
        if order != (_rd[1] if n % 2 else _rd[1][::-1]): err(f'Draft round {n} is not in snake order: {order}')
_m = lambda t: low(tagmatch.match(t, list(P), admin.get('aliases'), admin.get('not_same', [])) or t)
entries = {_m(r[2]) for r in (sheet.rows(wb, 'Draft Entries') if 'Draft Entries' in wb.sheetnames else [])
           if r and c(r[2]) and c(r[9]) == ds and c(r[1]) in ('Player', 'GM')}
taken = {low(p['player']) for p in D['draft']['picks'] if p['player']}
if len(D['pool']) != len(entries - taken): err(f'Draft pool shows {len(D["pool"])} players, sign-ups give {len(entries - taken)}')
if D.get('next'):
    gm = {c(r[7]) for r in sheet.rows(wb, 'Draft Entries') if r and c(r[1]) == 'GM' and c(r[9]) == D['next']['s'] and c(r[7])}
    if {disp(t) for t in gm} != set(D['next']['teams']): err(f'{D["next"]["s"]} registered teams {sorted(gm)} do not match the site {D["next"]["teams"]}')

# ---- 9b. 6s tournaments: re-read the 6s tabs and compare ----
SX = D.get('sixes')
if '6s Setup' in wb.sheetnames:
    def rows6(tab):
        if tab not in wb.sheetnames: err(f'{tab} tab is missing'); return []
        return [(i, r) for i, r in enumerate(wb[tab].iter_rows(min_row=5, values_only=True), start=5) if r and c(r[0])]
    is_n = lambda v: isinstance(v, (int, float))
    _tab = {low(r[0]) for r in sheet.rows(wb, 'Players') if c(r[0])}
    _base = [n for n, p in P.items() if p['seasons'] or low(n) in _tab]      # 4v4 names only, as build_data.py matches against
    _p6 = lambda t: tagmatch.match(t, _base, admin.get('aliases'), admin.get('not_same', [])) or c(t)
    setup6 = {c(r[0]): r for _, r in rows6('6s Setup')}
    if set(setup6) != set((SX or {}).get('seasons', {})): err(f'6s seasons on the site {sorted((SX or {}).get("seasons", {}))} do not match 6s Setup {sorted(setup6)}')
    g6, reg6, seen_reg = {}, collections.defaultdict(lambda: collections.defaultdict(list)), {}
    for i, r in rows6('6s Teams'):
        s, team, tag = c(r[1]), disp(r[2]), c(r[4])
        if s not in setup6: err(f'6s Teams row {i}: season "{s}" is not in 6s Setup'); continue
        if not tag:
            reg6[s][team]; continue        # team registered, roster to follow
        k = (s, low(_p6(tag)))
        if k in seen_reg: err(f'6s Teams row {i}: {tag} is already registered for {seen_reg[k]}')
        seen_reg[k] = team; reg6[s][team].append((tag, r[5], c(r[6])))
        if not is_n(r[5]) or not 1 <= r[5] <= 99: err(f'6s Teams row {i}: {tag} has no jersey number from 1 to 99')
    for i, r in rows6('6s Games'):
        gid, s = c(r[0]), c(r[1])
        if gid in g6: err(f'6s Games row {i}: duplicate game ID {gid}')
        if not re.fullmatch(r'6S\d+-G\d+', gid) or gid.split('-')[0] != s: err(f'6s Games row {i}: ID "{gid}" should be {s or "6S#"}-G#')
        if s not in setup6: err(f'{gid}: season "{s}" is not in 6s Setup'); continue
        stg = c(r[8])
        if stg not in ('', 'Quarterfinal', 'Semifinal', 'Final'): err(f'{gid}: Stage "{stg}" is not Quarterfinal, Semifinal or Final')
        if is_n(r[4]) != is_n(r[6]): err(f'{gid}: only one score is filled in')
        done = is_n(r[4]) and is_n(r[6])
        if done and r[4] == r[6]: err(f'{gid}: tied score {int(r[4])}-{int(r[6])}')
        g6[gid] = dict(s=s, home=disp(r[3]), away=disp(r[5]), hs=int(r[4]) if done else None, as_=int(r[6]) if done else None, dec=c(r[7]), stage=stg or 'Regular', done=done)
    st6 = collections.defaultdict(lambda: collections.defaultdict(lambda: dict(sk=0, gk=0, goals=0)))
    for tab, ti in (('6s Skaters', 14), ('6s Goalies', 5)):
        for i, r in rows6(tab):
            gid = c(r[0]); g = g6.get(gid)
            if not g: err(f'{tab} row {i}: game {gid} is not in 6s Games'); continue
            if not g['done']: err(f'{tab} row {i}: {gid} has stats but no score'); continue
            tag = _p6(r[1]); team = disp(r[ti]) if len(r) > ti and c(r[ti]) else seen_reg.get((g['s'], low(tag)), '')
            if not team: err(f'{tab} row {i}: {c(r[1])} is not registered in 6s Teams and has no Team typed'); continue
            if team not in (g['home'], g['away']): err(f'{tab} row {i}: {c(r[1])} plays for {team}, who did not play in {gid}')
            if reg6[g['s']].get(team) and seen_reg.get((g['s'], low(tag))) != team: warn(f'{gid}: {c(r[1])} played for {team} but is not on their registered 6s roster')
            x = st6[gid][team]
            if tab == '6s Skaters':
                x['sk'] += 1; x['goals'] += int(float(r[3] or 0))
                if c(r[2]) not in ('C', 'LW', 'RW', 'LD', 'RD'): err(f'{tab} row {i}: position "{c(r[2])}" should be C, LW, RW, LD or RD')
            else:
                x['gk'] += 1
                if is_n(r[2]) and is_n(r[3]) and r[2] > r[3]: err(f'{tab} row {i}: {c(r[1])} has more saves than shots')
    for s, row in setup6.items():
        O = (SX or {}).get('seasons', {}).get(s)
        if not O: continue
        G = {k: g for k, g in g6.items() if g['s'] == s}
        site = {g['id']: g for g in O['games']}
        if set(site) != set(G): err(f'{s}: games on the site do not match 6s Games: {sorted(set(site) ^ set(G))}')
        for gid, g in G.items():
            for k in ('home', 'away', 'hs', 'as_', 'stage', 'done'):
                if gid in site and site[gid][k] != g[k]: err(f'{gid}: {k} is {g[k]!r} in the sheet but {site[gid][k]!r} on the site')
            for t in (g['home'], g['away']):
                if g['done'] and reg6[s] and t not in reg6[s]: err(f'{gid}: {t} is not a registered 6s team')
            if g['done'] and not (g['hs'] + g['as_'] == 1 and not st6.get(gid)):
                for t, sc in ((g['home'], g['hs']), (g['away'], g['as_'])):
                    x = st6[gid].get(t, dict(sk=0, gk=0, goals=0))
                    if not x['sk']: err(f'{gid}: no skater rows for {t}')
                    elif x['sk'] != 5: warn(f'{gid}: {x["sk"]} skater rows for {t}, expected 5')
                    if x['gk'] != 1: warn(f'{gid}: {x["gk"]} goalie rows for {t}, expected 1')
                    if x['sk'] and x['goals'] != sc: warn(f'{gid}: {t} skater goals add up to {x["goals"]} but the score says {sc}')
        # league phase: N different opponents, once each; table recomputed
        lg = [g for g in G.values() if g['stage'] == 'Regular']; need = int(row[4] or 3); opp = collections.defaultdict(list)
        t = collections.defaultdict(lambda: [0, 0, 0, 0, 0, 0])
        for g in lg:
            opp[g['home']].append(g['away']); opp[g['away']].append(g['home'])
            if not g['done']: continue
            for a, f, ag in ((g['home'], g['hs'], g['as_']), (g['away'], g['as_'], g['hs'])):
                x = t[a]; x[0] += 1; x[5] += f - ag
                if f > ag: x[1] += 1; x[4] += 2
                elif g['dec'] in ('OT', 'SO'): x[3] += 1; x[4] += 1
                else: x[2] += 1
        for a, o in opp.items():
            if a in o: err(f'{s}: {a} is drawn against itself')
            if len(set(o)) != len(o): err(f'{s}: {a} meets the same opponent twice in the league phase')
            if len(o) != need: warn(f'{s}: {a} has {len(o)} league games, Setup says {need}')
        for r in O['standings']:
            if [r['gp'], r['w'], r['l'], r['otl'], r['pts'], r['gd']] != t.get(r['team'], [0] * 6): err(f'{s} table: {r["team"]} does not match the sheet')
        if set(t) - {r['team'] for r in O['standings']}: err(f'{s} table is missing a team')
        B = O['bracket']; T = O['standings']
        if B['seeded']:
            fixed = {low(x) for x in (admin.get('sixes') or {}).get('tiebreak', {}).get(s, [])}
            for a, b in zip(T, T[1:]):
                if a['rank'] <= B['size'] and (a['pts'], a['w'], a['gd']) == (b['pts'], b['w'], b['gd']) and not {low(a['team']), low(b['team'])} <= fixed:
                    warn(f'{s}: {a["team"]} and {b["team"]} are level on points, wins and goal difference for seeds {a["rank"]}/{b["rank"]}. RULING NEEDED before the playoffs: add the order to admin.json sixes.tiebreak.{s}')
        elif any(g['stage'] != 'Regular' and g['done'] for g in G.values()): err(f'{s}: a playoff game has a score but the league phase is not finished')
        if B['unmatched'] and B['seeded']: err(f'{s} playoff games that do not fit the bracket: {B["unmatched"]} (check teams and Stage against the seeds)')
        for team, pl in reg6[s].items():
            if not pl:
                warn(f'{s}: {team} is registered with no roster yet'); continue
            if len(pl) > 11: err(f'{s}: {team} has {len(pl)} registered players, the 6s maximum is 11')
            if len(pl) < 6: warn(f'{s}: {team} has {len(pl)} registered players, 6 are needed to play')
            if not any(x[2] == 'G' for x in pl): warn(f'{s}: {team} has no goalie registered')
            dup = [n for n, k in collections.Counter(x[1] for x in pl).items() if k > 1]
            if dup: warn(f'{s}: {team} uses jersey number {dup} more than once')
        if set(reg6[s]) != {t['name'] for t in O['teams']}: err(f'{s}: teams on the site do not match 6s Teams')
        q = O['rating']
        if st6 and any(g['s'] == s for g in G.values() if g['done']):
            if q['setting'].lower() == 'auto': warn(f'{s}: scoring multiplier is auto, now {q["used"]} (4v4 points per skater ÷ 6s points per skater = {q["measured"]}, capped at 1). Type the number into 6s Setup after the final to lock it')
            elif q['measured'] and abs(q['measured'] - q['used']) > 0.25: warn(f'{s}: scoring multiplier is set to {q["used"]} but the games measure {q["measured"]}')
    for m in (SX or {}).get('matched', []): warn(f'6s gamertag "{m["typed"]}" matched to existing player {m["player"]} (add to admin.json not_same if wrong)')
elif SX: err('The site has 6s data but the sheet has no 6s Setup tab')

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
