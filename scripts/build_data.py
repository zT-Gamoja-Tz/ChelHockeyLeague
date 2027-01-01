"""CEHL website data builder.

Reads the season workbook (CHL_S{n}.xlsx export of the native Google Sheet) plus data/admin.json
and writes the site data file. Everything season-specific is read from the sheet:
  Setup        current season, team list, draft settings
  Results      every game (Stage column = playoff round)
  Skaters / Goalies   per-game stat rows
  Players      roster: team, type, status, Jersey # (column headed "Jersey #")
  Fixtures     scheduled two-game series
  Moves        trades / signings / releases
  Draft Picks  draft board for the season named in B2
  Draft Entries  public sign-up rows (the private Reserved tab is never read)
  6s ...       the 6v6 tournaments (see scripts/sixes.py); separate competition, shared player rating

Usage: python3 scripts/build_data.py <workbook.xlsx> [admin.json] [out.json]
"""
import json, collections, datetime, sys, os, re
import statistics as st
import numpy as np
import openpyxl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tagmatch, sixes, sheet

SRC = sys.argv[1] if len(sys.argv) > 1 else 'CHL.xlsx'
ADMIN = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(__file__), '..', 'data', 'admin.json')
OUT = sys.argv[3] if len(sys.argv) > 3 else 'site/data.json'
wb = openpyxl.load_workbook(SRC, data_only=True)
admin = json.load(open(ADMIN)) if os.path.exists(ADMIN) else {}
WARN = []          # surfaced by validate.py


def clean(s): return str(s).strip() if s is not None else ''
def num(v, d=0.0):
    try: return float(v)
    except (TypeError, ValueError): return d
def snum(s):
    m = re.search(r'\d+', clean(s)); return int(m.group()) if m else 0


# ---------- setup ----------
setup_rows = list(wb['Setup'].iter_rows(values_only=True))
def setup(label, default=None):
    for r in setup_rows:
        if r and clean(r[0]).lower().rstrip() == label.lower(): return r[1]
    return default
SETUP_TEAMS = sheet.setup_teams(wb['Setup'])
CUR = clean(setup('Current season')) or 'S1'
NEXT = 'S%d' % (snum(CUR) + 1)
PICKS_PER_TEAM = int(num(setup('Draft picks per team'), 7)) or 7

# ---------- names ----------
players_tab = [r for r in sheet.rows(wb, 'Players') if clean(r[0])]
canon = {}
for r in players_tab: canon.setdefault(clean(r[0]).lower(), clean(r[0]))
def pname(s):
    s = clean(s); return canon.setdefault(s.lower(), s)

team_canon = {t.lower(): t for t in SETUP_TEAMS}
def tname(s):
    s = clean(s)
    if not s: return ''
    return team_canon.setdefault(s.lower(), s)
DISPLAY = {'lv obliteration unit': 'LV Obliteration Unit', 'goodvibes hockey': 'Good Vibes Hockey'}
DISPLAY.update({k.lower(): v for k, v in (admin.get('display_names') or {}).items()})
def disp(t): return DISPLAY.get(clean(t).lower(), clean(t))

roster_team = {pname(r[0]): tname(r[1]) for r in players_tab}
roster_type = {pname(r[0]): (clean(r[2]) or ('Walk-on' if clean(r[8]) == '🚷' else 'Drafted')) for r in players_tab}
roster_status = {pname(r[0]): clean(r[8]) for r in players_tab}
roster_jersey = {pname(r[0]).lower(): int(r[14]) for r in players_tab if isinstance(r[14], (int, float)) and 1 <= int(r[14]) <= 99}

# ---------- results ----------
VOID = set(admin.get('void_games', []))
WO = admin.get('week_override', {})
STAGES = {'': 'Regular', 'Regular': 'Regular', 'Semifinal': 'Semifinal', 'Final': 'Final',
          'Consolation SF': 'Consolation SF', '5th Place': '5th Place', '3rd Place': '3rd Place', '7th Place': '7th Place'}
results = []
for r in sheet.rows(wb, 'Results'):
    if not r[0] or clean(r[0]) in VOID: continue
    stg = clean(r[11]) if len(r) > 11 else ''
    results.append(dict(id=clean(r[0]), season=clean(r[1]), week=int(num(r[2])), home=tname(r[3]), hs=int(num(r[4])),
                        away=tname(r[5]), as_=int(num(r[6])), dec=clean(r[7]) or 'REG', stage=STAGES.get(stg, stg)))
for g in results:
    if g['id'] in WO: g['week'] = int(WO[g['id']])
SEASONS = sorted({g['season'] for g in results} | {CUR}, key=snum)
gmeta = {g['id']: g for g in results}

# registered teams (GM sign-ups) join their season automatically
de_rows = []
if 'Draft Entries' in wb.sheetnames:
    de_rows = [r for r in sheet.rows(wb, 'Draft Entries') if clean(r[2])]
def gm_teams(season):
    out = []
    for r in de_rows:
        if clean(r[1]) == 'GM' and clean(r[9]) == season and clean(r[7]):
            t = tname(r[7])
            if t not in out: out.append(t)
    return out
CUR_TEAMS = []
for _t in SETUP_TEAMS + gm_teams(CUR):   # one entry per team even if the GM typed the name differently from Setup
    if disp(_t) not in {disp(x) for x in CUR_TEAMS}: CUR_TEAMS.append(_t)
# teams confirmed in Setup whose GM has not signed up yet: the site marks their roster "to be confirmed"
_gm_cur = {disp(t) for t in gm_teams(CUR)}
_signed = {clean(r[2]).lower() for r in sheet.rows(wb, 'Draft Entries') if r and clean(r[9]) == CUR}
def _roster_in(t):   # every player listed on the team has signed up for the current season
    tags = [clean(p).lower() for p, x in roster_team.items() if disp(x) == disp(t)]
    return bool(tags) and all(x in _signed for x in tags)
ROSTER_TBC = [disp(t) for t in CUR_TEAMS if disp(t) not in _gm_cur and not _roster_in(t)]


def standings(season, teams=()):
    t = collections.defaultdict(lambda: dict(gp=0, w=0, l=0, otl=0, pts=0, gf=0, ga=0, form=[]))
    for g in results:
        if g['season'] != season or g['stage'] != 'Regular': continue
        h, a = g['home'], g['away']
        win, lose = (h, a) if g['hs'] > g['as_'] else (a, h)
        for side, gf, ga in ((h, g['hs'], g['as_']), (a, g['as_'], g['hs'])):
            t[side]['gp'] += 1; t[side]['gf'] += gf; t[side]['ga'] += ga
        t[win]['w'] += 1; t[win]['pts'] += 2; t[win]['form'].append('W')
        if g['dec'] in ('OT', 'SO'): t[lose]['otl'] += 1; t[lose]['pts'] += 1; t[lose]['form'].append('O')
        else: t[lose]['l'] += 1; t[lose]['form'].append('L')
    for tm in teams: t[tm]
    rows = []
    for k, v in t.items():
        rows.append(dict(team=disp(k), key=k, **{x: v[x] for x in ('gp', 'w', 'l', 'otl', 'pts', 'gf', 'ga')},
                         gd=v['gf'] - v['ga'], form=''.join(v['form'][-5:]),
                         pct=round(v['pts'] / (2 * v['gp']), 3) if v['gp'] else 0))
    rows.sort(key=lambda x: (-x['pts'], -x['w'], -x['gd'], x['team'].lower()))
    for i, r in enumerate(rows): r['rank'] = i + 1
    return rows

STAND = {s: standings(s, CUR_TEAMS if s == CUR else ()) for s in SEASONS}
strength = {s: {r['key']: (r['pct'] if r['gp'] else .5) for r in STAND[s]} for s in SEASONS}

def opp_mult(season, team, gid):
    g = gmeta.get(gid)
    if not g: return 1.0
    opp = g['away'] if g['home'] == team else g['home']
    return 0.85 + 0.30 * strength[season].get(opp, .5)

# ---------- per-game player rows ----------
def posgrp(p): return {'C': 'C', 'LW': 'W', 'RW': 'W', 'LD': 'D', 'RD': 'D', 'D': 'D', 'G': 'G'}.get(p, 'W')
def secs(pt):
    if isinstance(pt, datetime.time): return pt.hour * 60 + pt.minute
    x = clean(pt).split(':')
    return int(x[0]) * 60 + int(x[1]) if len(x) == 2 and all(i.isdigit() for i in x) else 0
def row_stage(gid, fallback):
    g = gmeta.get(gid)
    return g['stage'] if g else ('Regular' if clean(fallback) in ('', 'Regular') else 'Playoffs')
def row_week(gid, wk):
    if gid in WO: return int(WO[gid])
    g = gmeta.get(gid)
    return g['week'] if g else int(num(wk))

sk = []
for r in sheet.rows(wb, 'Skaters'):
    if not r[0] or not clean(r[1]) or clean(r[0]) in VOID: continue
    gid = clean(r[0])
    sk.append(dict(psec=secs(r[13]), gid=gid, p=pname(r[1]), pos=clean(r[2]), g=num(r[3]), a=num(r[4]), pm=num(r[5]), hit=num(r[6]),
                   blk=num(r[7]), tk=num(r[8]), gv=num(r[9]), sh=num(r[10]),
                   shg=(num(r[3]) if isinstance(r[10], (int, float)) or clean(r[10]) != '' else 0.0),  # goals in games with shots logged
                   pas=r[11] if isinstance(r[11], (int, float)) else None, fo=r[12] if isinstance(r[12], (int, float)) else None,
                   team=tname(r[14]), wk=row_week(gid, r[18]), season=clean(r[19]) or gid.split('-')[0], stage=row_stage(gid, r[20])))
gk = []
for r in sheet.rows(wb, 'Goalies'):
    if not r[0] or not clean(r[1]) or clean(r[0]) in VOID: continue
    gid = clean(r[0])
    gk.append(dict(gid=gid, p=pname(r[1]), sv=num(r[2]), sa=num(r[3]), ga=num(r[4]) if r[4] is not None else num(r[3]) - num(r[2]),
                   team=tname(r[6]), wk=row_week(gid, r[8]), season=clean(r[9]) or gid.split('-')[0], stage=row_stage(gid, r[10]), pos='G'))
# ---------- 6s tournaments: own tables and stats, same players ----------
_known = list(dict.fromkeys(canon.values()))
MATCH6 = []
def pname6(t):
    t = clean(t); m = tagmatch.match(t, _known, admin.get('aliases'), admin.get('not_same', []))
    if m and tagmatch.norm(m) != tagmatch.norm(t) and (t, m) not in MATCH6: MATCH6.append((t, m))
    return m or pname(t)
SIX = sixes.load(wb, tname, pname6)
_tb6 = (admin.get('sixes') or {}).get('tiebreak', {})
for S6 in SIX.values():
    S6['table'] = sixes.standings(S6, disp, _tb6.get(S6['s'], ()))
    S6['bracket'] = sixes.bracket(S6, S6['table'], disp)
    S6['mult'], S6['measured'] = sixes.multiplier(S6, sk)
    strength[S6['s']] = {r['key']: (r['pct'] if r['gp'] else .5) for r in S6['table']}
    for g in S6['games']:
        if g['done']: gmeta[g['id']] = dict(g, season=S6['s'], week=1)
sk4, gk4 = list(sk), list(gk)      # 4v4 rows only: every benchmark below is set on these, so 6s games can't shift 4v4 ratings
for S6 in SIX.values(): sk += S6['sk']; gk += S6['gk']
def sorder(s):
    # place of a season in time: a 6s season sits just after the 4v4 season it is "Rated after"
    return (snum(SIX[s]['after']) if s in SIX and SIX[s]['after'] else snum(clean(s).replace('6S', '')) - 1) + 0.5 if sixes.is_six(s) else snum(s)
def mult6(r): return SIX[r['season']]['mult'] if r.get('x6') else 1.0

for row in sk + gk:
    row['grp'] = posgrp(row['pos'])
    g = gmeta.get(row['gid'], {})
    row['m'] = opp_mult(row['season'], row['team'], row['gid']) if row['team'] in (g.get('home'), g.get('away')) else 1.0

# ---- rating v2 (approved 17 Dec): expectation-adjusted, linemate-adjusted, benchmarked on all seasons pooled ----
LAMBDA, LM, SHRINK = 0.5, 0.25, 6.0
MET = ('g', 'a', 'blk', 'tk', 'hit', 'gv', 'pm')
def _tp_op(row):
    g = gmeta.get(row['gid'])
    if not g or row['team'] not in (g['home'], g['away']): return None
    opp = g['away'] if g['home'] == row['team'] else g['home']
    return strength[row['season']].get(row['team'], .5), strength[row['season']].get(opp, .5)
BENCH = {}
for grp in 'CWD':
    rows = [(r, c) for r in sk4 if posgrp(r['pos']) == grp for c in [_tp_op(r)] if c]
    if len(rows) < 10: continue
    X = np.array([[1, c[0], c[1]] for _, c in rows])
    BENCH[grp] = {m: np.linalg.lstsq(X, np.array([r[m] for r, _ in rows]), rcond=None)[0] for m in MET}
for r in sk:
    grp = posgrp(r['pos']); c = _tp_op(r)
    k6 = mult6(r)   # 6s scoring multiplier: goals, assists and +/- only
    raw = k6 * (3*r['g'] + 2*r['a'] + 0.5*r['pm']) + 0.9*r['blk'] + 0.7*r['tk'] + 0.25*r['hit'] - 0.6*r['gv']
    if grp in BENCH and c:
        b = BENCH[grp]
        ex = {m: b[m][0] + b[m][1]*c[0] + b[m][2]*c[1] for m in MET}
        raw -= LAMBDA * (3*ex['g'] + 2*ex['a'] + 0.9*ex['blk'] + 0.7*ex['tk'] + 0.25*ex['hit'] + 0.5*ex['pm'] - 0.6*ex['gv'])
    if r['pas'] is not None: raw += 3 * (r['pas'] - 0.80)
    if grp == 'C' and r['fo'] is not None: raw += 2 * (r['fo'] - 0.5)
    r['raw'] = raw * r['m']
_byg = collections.defaultdict(list)
for r in sk: _byg[(r['gid'], r['team'])].append(r)
_lm = {}
for r in sk:
    mates = [m for m in _byg[(r['gid'], r['team'])] if m is not r]
    w = sum(max(m['psec'], 1) for m in mates)
    _lm[id(r)] = LM * sum(m['raw'] * max(m['psec'], 1) for m in mates) / w if (mates and w) else 0.0
for r in sk: r['raw'] -= _lm[id(r)]
LG_GA_PER_SA = sum(r['ga'] for r in gk4) / max(1, sum(r['sa'] for r in gk4))
LG_SVP = 1 - LG_GA_PER_SA
for r in gk:
    r['gsax'] = r['sa'] * LG_GA_PER_SA - r['ga']
    ga = r['ga'] * mult6(r)   # in 6s a goal against costs the goalie less by the same multiplier
    svp = (r['sa'] - ga) / r['sa'] if r.get('x6') and r['sa'] else r['sv'] / r['sa'] if r['sa'] else LG_SVP
    r['raw'] = (r['sa'] * LG_GA_PER_SA - ga + 0.06 * r['sv'] + 4 * (svp - LG_SVP)) * r['m']

allrows = sk + gk
for grp in 'CWDG':
    vals = [r['raw'] for r in sk4 + gk4 if r['grp'] == grp]
    if not vals: continue
    mu, sd = st.mean(vals), (st.pstdev(vals) or 1)
    for r in allrows:
        if r['grp'] == grp: r['gr'] = max(50, min(99, 80 + 7 * (r['raw'] - mu) / sd))

# ---------- weekly ratings ----------
WEEKS = sorted({(r['season'], r['wk']) for r in allrows} | {(g['season'], g['week']) for g in results}, key=lambda x: (sorder(x[0]), x[1]))
adj = collections.defaultdict(list)
for a in admin.get('adjustments', []): adj[(a['season'], int(a['week']))].append(a)
BASE_GP, UP, DOWN, DECAY = 6, 3, -5, -1
def week_is_po(s, w): return any(g['stage'] != 'Regular' for g in results if g['season'] == s and g['week'] == w)
def team_played(t, s, w):
    return bool(t) and t != 'Free Agent' and any(t in (g['home'], g['away']) and g['stage'] == 'Regular'
                                                  and not (g['hs'] + g['as_'] == 1 and g['id'] not in ROW_IDS)
                                                  for g in results if g['season'] == s and g['week'] == w)
def week_complete(s, w):
    fx = [f for f in FIX_RAW if f[0] == s and f[1] == w]
    return all(sum(1 for g in results if g['season'] == s and g['week'] == w and {g['home'].lower(), g['away'].lower()} == {f[2], f[3]}) >= 2
               for f in fx) if fx else True
RECENT_N, RECENT_K, RECENT_CAP = 6, 0.25, 3.0
CURVE = [(-3.0, 55), (0.0, 62), (1.0, 70), (2.0, 75), (3.0, 80), (4.0, 84), (5.0, 88.5), (6.5, 90.5), (8.0, 92), (9.5, 92.8), (11.0, 93), (13.0, 95), (15.0, 97)]
def curve(x):
    if x <= CURVE[0][0]: return CURVE[0][1]
    for (x0, y0), (x1, y1) in zip(CURVE, CURVE[1:]):
        if x <= x1: return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return CURVE[-1][1]
def career_rating(raws):
    n = len(raws); v = curve(st.mean(raws))
    base = (n * v + SHRINK * 80) / (n + SHRINK)
    rec = curve(st.mean(raws[-RECENT_N:])) if n >= BASE_GP else v
    bias = max(-RECENT_CAP, min(RECENT_CAP, RECENT_K * (rec - v)))
    return round(max(58, min(98, base + bias)))
ROW_IDS = {r['gid'] for r in allrows}
GOALIE_MAIN = {p for p in {r['p'] for r in allrows} if collections.Counter(r['grp'] == 'G' for r in allrows if r['p'] == p).most_common(1)[0][0]}
FIX_RAW = []
if 'Fixtures' in wb.sheetnames:
    for r in sheet.rows(wb, 'Fixtures'):
        if r and clean(r[0]).startswith('S') and r[1]: FIX_RAW.append((clean(r[0]), int(num(r[1])), tname(r[2]).lower(), tname(r[3]).lower()))
for f in admin.get('fixtures', []): FIX_RAW.append((f['s'], int(f['w']), tname(f['home']).lower(), tname(f['away']).lower()))
by_pw = collections.defaultdict(list)
for r in allrows: by_pw[(r['p'], r['season'], r['wk'])].append(r)
players = sorted({r['p'] for r in allrows}, key=str.lower)
HAS_S = {r['p'] for r in sk}

# finished seasons: who took the missed-week -1, frozen in admin.json because the Players tab only holds today's rosters
MISSED = {(s, int(w)): {pname(n).lower() for n in names} for s, wk in admin.get('missed_weeks', {}).items() for w, names in wk.items()}

def run_engine(role):
    state = {}; history = collections.defaultdict(list); weekly_moves = {}
    for (s, w) in WEEKS:
        moves = []
        for p in players:
            stt = state.setdefault(p, dict(games=[], raws=[], rating=None, adj=0))
            rows = [r for r in by_pw.get((p, s, w), []) if (r['grp'] == 'G') == (role == 'G')]
            if rows:
                stt['games'] += [r['gr'] for r in rows]
                stt['raws'] += [r['raw'] if r['grp'] != 'G' else 3.0 + 0.29 * (r['gr'] - 80) for r in rows]
                perf = st.mean(r['gr'] for r in rows)
                if stt['rating'] is None:
                    if len(stt['games']) >= BASE_GP:
                        stt['rating'] = career_rating(stt['raws'])
                        history[p].append(dict(s=s, w=w, r=stt['rating'], d=0, note='Base rating set'))
                else:
                    # career anchor (+ admin adjustments), but the weekly move is capped at UP / DOWN
                    target = max(58, min(98, career_rating(stt['raws']) + stt['adj']))
                    d = max(DOWN, min(UP, target - stt['rating']))
                    new = stt['rating'] + d; stt['rating'] = new
                    history[p].append(dict(s=s, w=w, r=new, d=d, perf=round(perf, 1)))
                    moves.append((p, d))
            elif (stt['rating'] is not None and role == ('G' if p in GOALIE_MAIN else 'S')
                  and (p.lower() in MISSED.get((s, w), ()) if s != CUR else
                       week_complete(s, w) and not week_is_po(s, w) and team_played(roster_team.get(p, ''), s, w))):
                # on an active roster, the team played this week and the player didn't: -1, once the week is complete
                stt['rating'] = max(58, stt['rating'] + DECAY); stt['adj'] += DECAY
                history[p].append(dict(s=s, w=w, r=stt['rating'], d=DECAY, note='Did not play'))
                moves.append((p, DECAY))
            for a in adj.get((s, w), []):
                if pname(a['player']) == p and role == ('S' if p in HAS_S else 'G'):
                    stt['adj'] += int(a['delta'])
                    if stt['rating'] is not None: stt['rating'] = max(58, min(98, stt['rating'] + int(a['delta'])))
                    h = history[p][-1] if history[p] and history[p][-1]['s'] == s and history[p][-1]['w'] == w else None
                    if h: h['r'] = stt['rating']; h['d'] += int(a['delta']); h['admin'] = a.get('note', 'Admin adjustment')
                    else: history[p].append(dict(s=s, w=w, r=stt['rating'], d=int(a['delta']), admin=a.get('note', 'Admin adjustment')))
        weekly_moves[(s, w)] = moves
    return state, history, weekly_moves

state_S, hist_S, moves_S = run_engine('S')
state_G, hist_G, moves_G = run_engine('G')

# ---------- player profiles ----------
def agg(rows):
    out = collections.Counter()
    for r in rows:
        for k in ('g', 'a', 'pm', 'hit', 'blk', 'tk', 'gv', 'sh', 'shg', 'sv', 'sa', 'ga', 'psec'):
            if k in r: out[k] += r[k]
    out['gp'] = len({r['gid'] for r in rows})
    out['p'] = out['g'] + out['a']
    pas = [r['pas'] for r in rows if r.get('pas') is not None]
    fo = [r['fo'] for r in rows if r.get('fo') is not None and r['grp'] == 'C']
    d = dict(out)
    d['pas'] = round(st.mean(pas), 3) if pas else None
    d['fo'] = round(st.mean(fo), 3) if fo else None
    d['fog'] = len(fo)
    # shooting % only counts goals from games where shots were logged (blank SH cells would inflate it)
    if out['sh']: d['shp'] = round(out['shg'] / out['sh'], 3)
    d.pop('shg', None)
    if out['gp']: d['gaa'] = round(out.get('ga', 0) / out['gp'], 2) if out.get('sa') else None
    if out['sa']:
        d['svp'] = round(out['sv'] / out['sa'], 3); d['gsax'] = round(out['sa'] * LG_GA_PER_SA - out['ga'], 1)
    return d

prow = collections.defaultdict(list)
for r in allrows: prow[r['p']].append(r)
def primary(p): return collections.Counter(r['grp'] for r in prow[p]).most_common(1)[0][0]
def pg(p, keys):
    rs = [r for r in prow[p] if r['grp'] != 'G']; n = len(rs) or 1
    return {k: sum(r[k] for r in rs) / n for k in keys}
K = ('g', 'a', 'hit', 'blk', 'tk', 'gv')
fwd = [pg(p, K) for p in players if primary(p) in 'CW']
dfn = [pg(p, K) for p in players if primary(p) == 'D']
def pct(lst, key, q):
    v = sorted(x[key] for x in lst) or [0]; return v[min(len(v) - 1, int(q * len(v)))]
def pct2(lst, f, q):
    v = sorted(f(x) for x in lst) or [0]; return v[min(len(v) - 1, int(q * len(v)))]
def playstyle(p):
    grp = primary(p)
    if grp == 'G':
        d = agg([r for r in prow[p] if r['grp'] == 'G'])
        if d.get('svp', 0) >= 0.80: return 'Butterfly'
        if d['sa'] / max(1, d['gp']) >= 16: return 'Hybrid'
        return 'Standup'
    x = pg(p, K); pts = x['g'] + x['a']; dfa = x['blk'] + x['tk']
    if grp in 'CW':
        hi_pts = pts >= pct2(fwd, lambda y: y['g'] + y['a'], .6)
        if x['hit'] >= pct(fwd, 'hit', .8) and not hi_pts: return 'Enforcer'
        if hi_pts and x['hit'] >= pct(fwd, 'hit', .6): return 'Power Forward'
        if hi_pts and x['g'] >= 1.25 * x['a']: return 'Sniper'
        if hi_pts and x['a'] >= 1.25 * x['g']: return 'Playmaker'
        if dfa >= pct2(fwd, lambda y: y['blk'] + y['tk'], .55): return 'Two-Way Forward'
        if x['hit'] + dfa >= pct2(fwd, lambda y: y['hit'] + y['blk'] + y['tk'], .5): return 'Grinder'
        return 'Sniper' if x['g'] >= x['a'] else 'Playmaker'
    hi = pts >= pct2(dfn, lambda y: y['g'] + y['a'], .6)
    if x['hit'] >= pct(dfn, 'hit', .75) and not hi: return 'Enforcer Defenseman'
    if hi and dfa < pct2(dfn, lambda y: y['blk'] + y['tk'], .5): return 'Offensive Defenseman'
    if not hi and dfa >= pct2(dfn, lambda y: y['blk'] + y['tk'], .5): return 'Defensive Defenseman'
    return 'Two-Way Defenseman'

def main_team(rs):
    c = collections.Counter(r['team'] for r in rs if r['team'] and r['team'] != 'Free Agent').most_common(1)
    return disp(c[0][0]) if c else 'Free Agent'
def line(r): return f"{int(r['sv'])} SV / {int(r['sa'])} SA" if r['grp'] == 'G' else f"{int(r['g'])}G {int(r['a'])}A {int(r['pm']):+d}"

# jersey numbers: Players tab "Jersey #" wins; otherwise the latest number the player gave on a sign-up
KNOWN = list(dict.fromkeys(players + [pname(r[0]) for r in players_tab]))
MATCHED = []   # sign-up gamertags auto-matched to an existing player: (typed, existing)
def ent(tag):
    # a sign-up / draft gamertag that is clearly an existing player's tag picks up that player
    t = clean(tag)
    m = tagmatch.match(t, KNOWN, admin.get('aliases'), admin.get('not_same', []))
    if m and m != t:
        if (t, m) not in MATCHED and tagmatch.norm(t) != tagmatch.norm(m): MATCHED.append((t, m))
        return m
    return pname(t)
JERSEY = {}
for r in de_rows:
    n = r[12] if len(r) > 12 else None
    if isinstance(n, (int, float)) and 1 <= int(n) <= 99: JERSEY[ent(r[2]).lower()] = int(n)
JERSEY.update(roster_jersey)

POSNAME = {'C': 'Centre', 'W': 'Wing', 'D': 'Defence', 'G': 'Goalie'}
plist = []
for p in players:
    rs = prow[p]; grp = primary(p)
    rs4 = [r for r in rs if not r.get('x6')]     # season and all-time totals are 4s only; 6s totals sit in 'sixes'
    seasons = {}
    for s in SEASONS:
        srs = [r for r in rs if r['season'] == s and r['stage'] == 'Regular']
        prs = [r for r in rs if r['season'] == s and r['stage'] != 'Regular']
        if srs or prs:
            seasons[s] = dict(sk=agg([r for r in srs if r['grp'] != 'G']), gk=agg([r for r in srs if r['grp'] == 'G']),
                              team=main_team(srs or prs))
            if prs:
                seasons[s]['po'] = dict(sk=agg([r for r in prs if r['grp'] != 'G']), gk=agg([r for r in prs if r['grp'] == 'G']))
    six_s = {}
    for s in SIX:
        srs = [r for r in rs if r['season'] == s and r['stage'] == 'Regular']; prs = [r for r in rs if r['season'] == s and r['stage'] != 'Regular']
        if srs or prs:
            six_s[s] = dict(team=main_team(srs + prs), sk=agg([r for r in srs + prs if r['grp'] != 'G']), gk=agg([r for r in srs + prs if r['grp'] == 'G']))
    team = roster_team.get(p) or 'Free Agent'
    ph = (hist_G if grp == 'G' else hist_S)[p]
    stt = (state_G if grp == 'G' else state_S)[p]
    best = max(rs, key=lambda r: r['gr'])
    plist.append(dict(name=p, team=disp(team), grp=grp, pos=POSNAME[grp], style=playstyle(p),
                      rating=stt['rating'], gp=len(stt['games']), type=roster_type.get(p, ''), status=roster_status.get(p, ''),
                      hist=ph, seasons=seasons, **(dict(sixes=six_s) if six_s else {}), posplayed=dict(collections.Counter(r['pos'] for r in rs)),
                      best=dict(id=best['gid'], gr=round(best['gr'], 1), line=line(best)),
                      peak=max([h['r'] for h in ph if h['r'] is not None], default=None),
                      avg_gr=round(st.mean(r['gr'] for r in rs), 1),
                      career=dict(sk=agg([r for r in rs4 if r['grp'] != 'G' and r['stage'] == 'Regular']),
                                  gk=agg([r for r in rs4 if r['grp'] == 'G' and r['stage'] == 'Regular']),
                                  po=dict(sk=agg([r for r in rs4 if r['grp'] != 'G' and r['stage'] != 'Regular']),
                                          gk=agg([r for r in rs4 if r['grp'] == 'G' and r['stage'] != 'Regular']))),
                      games=[dict(id=r['gid'], s=r['season'], w=r['wk'], pos=r['pos'], gr=round(r['gr'], 1), line=line(r),
                                  po=r['stage'] != 'Regular')
                             for r in sorted(rs, key=lambda r: (sorder(r['season']), r['wk'], r['gid']))],
                      jersey=JERSEY.get(p.lower())))
# rostered players with no games yet still get a profile (team and jersey show straight away)
have = {x['name'].lower() for x in plist}
for r in players_tab:
    p = pname(r[0])
    if p.lower() in have: continue
    mp = clean(r[3]); grp = posgrp(mp) if mp else 'W'
    plist.append(dict(name=p, team=disp(roster_team.get(p) or 'Free Agent'), grp=grp, pos=POSNAME[grp], style='',
                      rating=None, gp=0, type=roster_type.get(p, ''), status=roster_status.get(p, ''), hist=[], seasons={},
                      posplayed={}, best=None, peak=None, avg_gr=None, career=dict(sk={}, gk={}, po=dict(sk={}, gk={})),
                      games=[], jersey=JERSEY.get(p.lower())))
TAX = {6: 6, 7: 4, 8: 2, 9: 1}
for x in plist:
    sS = state_S.get(x['name']); sG = state_G.get(x['name'])
    x['srating'] = sS['rating'] if sS and sS['rating'] is not None else None
    x['grating'] = sG['rating'] if sG and sG['rating'] is not None else None
    if x['srating'] is not None:
        sk_pos = {k: v for k, v in x['posplayed'].items() if k != 'G'}
        tot = sum(sk_pos.values()) or 1
        vb = min(2.0, 0.5 * max(0, sum(1 for v in sk_pos.values() if v / tot >= 0.25) - 1))
        x['srating'] = max(58, min(99, round(x['srating'] + vb - TAX.get(len(sS['games']), 0))))
    if x['grating'] is not None:
        x['grating'] = max(58, min(99, round(x['grating'] - TAX.get(len(sG['games']), 0))))
    tot = sum(x['posplayed'].values()) or 1
    x['vbonus'] = min(2.0, 0.5 * max(0, sum(1 for v in x['posplayed'].values() if v / tot >= 0.25) - 1))
    x['sdeduct'] = TAX.get(x['gp'], 0)
    x['rating'] = x['grating'] if x['grp'] == 'G' else x['srating']
for grp in 'CWDG':
    rated = sorted([x for x in plist if x['grp'] == grp and x['rating'] is not None], key=lambda x: -x['rating'])
    for i, x in enumerate(rated): x['posrank'] = i + 1; x['posof'] = len(rated)

# ---------- leaders (season, season playoffs "S2-PO", all-time) ----------
def leaders(scope):
    rows = []
    for x in plist:
        if scope == 'ALL': d = x['career']; team = x['team']
        elif scope.endswith('-PO'):
            s = scope[:-3]
            if 'po' not in x['seasons'].get(s, {}): continue
            d = x['seasons'][s]['po']; team = x['seasons'][s]['team']
        else:
            if scope not in x['seasons']: continue
            d = x['seasons'][scope]; team = x['seasons'][scope]['team']
        rows.append((x['name'], team, d.get('sk') or {}, d.get('gk') or {}))
    mn = 1 if scope.endswith('-PO') else 3
    def top(key, src='sk', rev=True, cond=lambda d: d.get('gp', 0) > 0, n=10):
        cand = [(nm, tm, d[key]) for nm, tm, sk_, gk_ in rows for d in [sk_ if src == 'sk' else gk_] if cond(d) and d.get(key) is not None]
        cand.sort(key=lambda c: (-c[2] if rev else c[2], c[0].lower()))
        return [dict(name=a, team=b, v=round(c, 3)) for a, b, c in cand[:n]]
    return dict(G=top('g'), A=top('a'), P=top('p'), PM=top('pm'), HIT=top('hit'), BLK=top('blk'), TK=top('tk'),
                FO=top('fo', cond=lambda d: d.get('fog', 0) >= mn), GV=top('gv', rev=False, cond=lambda d: d.get('gp', 0) >= mn),
                SVP=top('svp', 'gk', cond=lambda d: d.get('gp', 0) >= mn), SV=top('sv', 'gk'), GSAX=top('gsax', 'gk'))

# ---------- team of the week / season ----------
def best_lineup(rows, key, exclude=(), slots='CWDG'):
    out = []; used = set(exclude)
    for grp in slots:
        c = collections.defaultdict(list)
        for r in rows:
            if r['grp'] == grp and r['p'] not in used: c[r['p']].append(r)
        if not c: continue
        p, rs = max(c.items(), key=lambda kv: (key(kv[1]), kv[0].lower()))
        used.add(p); d = agg(rs)
        ln = (f"{int(d['sv'])} SV · {d.get('svp', 0):.3f} SV% · {d.get('gsax', 0):+.1f} GSAx" if grp == 'G'
              else f"{int(d['g'])}G {int(d['a'])}A {int(d['p'])}P · {int(d['pm']):+d} · {int(d['tk'])} TK")
        out.append(dict(pos=POSNAME[grp], name=p, team=main_team(rs), gp=d['gp'], line=ln,
                        score=round(st.mean(r['gr'] for r in rs), 1), impact=round(key(rs), 1)))
    return out
IMPACT = lambda g: sum(r['gr'] - 60 for r in g)
totw = []
for (s, w) in WEEKS:
    if s in SIX: continue      # 6s has its own team of the tournament
    rs = [r for r in allrows if r['season'] == s and r['wk'] == w and r['stage'] == 'Regular']
    if rs:
        t1 = best_lineup(rs, IMPACT)
        totw.append(dict(s=s, w=w, team=t1, team2=best_lineup(rs, IMPACT, exclude={x['name'] for x in t1})))
tots = {s: best_lineup([r for r in allrows if r['season'] == s and r['stage'] == 'Regular'], IMPACT) for s in SEASONS}
# Team of the Playoffs: same picker, playoff games only
topo = {s: t for s in SEASONS for t in [best_lineup([r for r in allrows if r['season'] == s and r['stage'] != 'Regular'], IMPACT)] if t}

# ---------- rating week, power ranking ----------
RWEEKS = [k for k in WEEKS if any(by_pw.get((p, k[0], k[1])) for p in players)]
last = RWEEKS[-1] if RWEEKS else (CUR, 0)
mv = sorted([m for m in (moves_S.get(last, []) + moves_G.get(last, [])) if m[1] != 0], key=lambda m: -m[1])
_rat = {x['name']: x['rating'] for x in plist}
risers = [dict(name=p, d=d, rating=_rat.get(p)) for p, d in mv if d > 0][:5]
fallers = [dict(name=p, d=d, rating=_rat.get(p)) for p, d in sorted(mv, key=lambda m: m[1]) if d < 0][:5]
def last_delta(x):
    h = x['hist'][-1] if x['hist'] else None
    return h['d'] if h and (h['s'], h['w']) == last else 0
power = [dict(name=x['name'], team=x['team'], pos=x['pos'], rating=x['rating'], d=last_delta(x))
         for x in sorted([x for x in plist if x['rating'] is not None], key=lambda x: (-x['rating'], x['name'].lower()))][:15]
last4 = next((k for k in reversed(RWEEKS) if k[0] not in SIX), (CUR, 0))   # latest 4v4 week
last_is_po = bool(last[1]) and last[0] not in SIX and all(g['stage'] != 'Regular' for g in results if (g['season'], g['week']) == last)
rating_week = dict(s=last[0], w=last[1], label=('Tournament' if last[0] in SIX else 'Playoffs' if last_is_po else f'Week {last[1]}'))

# ---------- fixtures (sheet Fixtures tab + admin.json) ----------
fixtures, _fk = [], set()
def fx_date(v):
    if hasattr(v, 'strftime'): return v.strftime('%Y-%m-%d')
    m = re.match(r'(\d{4}-\d\d-\d\d)', clean(v)); return m.group(1) if m else ''
def fx_time(v):
    if hasattr(v, 'strftime'): return v.strftime('%H:%M')
    if isinstance(v, (int, float)) and 0 <= v < 1: m = round(v * 1440); return f'{m // 60:02d}:{m % 60:02d}'
    m = re.match(r'(\d{1,2}):(\d\d)', clean(v)); return f'{int(m.group(1)):02d}:{m.group(2)}' if m else ''
def add_fx(s, w, h, a, when='', games=2, date='', time='', code=''):
    k = (s, int(w), tname(h).lower(), tname(a).lower())
    if k in _fk or not clean(h) or not clean(a): return
    _fk.add(k); fixtures.append(dict(s=s, w=int(w), home=disp(tname(h)), away=disp(tname(a)), when=when or f'Match week {int(w)}', games=int(games),
                                     **{k: v for k, v in (('date', fx_date(date)), ('time', fx_time(time)), ('code', clean(code))) if v}))
if 'Fixtures' in wb.sheetnames:
    for r in sheet.rows(wb, 'Fixtures'):
        if r and clean(r[0]).startswith('S') and r[1]: add_fx(clean(r[0]), num(r[1]), r[2], r[3], date=r[4], time=r[5], code=r[6])
for f in admin.get('fixtures', []): add_fx(f['s'], f['w'], f['home'], f['away'], f.get('when', ''), f.get('games', 2))
def fx_games(f):
    return [g for g in results if g['season'] == f['s'] and g['week'] == f['w'] and g['stage'] == 'Regular'
            and {disp(g['home']), disp(g['away'])} == {f['home'], f['away']}]

# ---------- playoffs (seeded from the final regular-season table) ----------
def playoffs(season):
    tbl = [r['key'] for r in STAND[season] if r['gp'] or season == CUR]
    po = [g for g in results if g['season'] == season and g['stage'] != 'Regular']
    reg_fx = [f for f in fixtures if f['s'] == season]
    reg_done = all(len(fx_games(f)) >= f['games'] for f in reg_fx) if reg_fx else bool(po)
    half = (len(tbl) + 1) // 2   # odd number of teams: the extra one plays the Winners bracket (Lee, 1 Jan 2027)
    used = set()
    def series(sid, label, stages, a, b):
        games = [g for g in po if a and b and {g['home'], g['away']} == {a, b}]
        for g in games: used.add(g['id'])
        wa = sum(1 for g in games if (g['hs'] > g['as_']) == (g['home'] == a))
        wb_ = len(games) - wa
        win = a if wa >= 2 else b if wb_ >= 2 else None
        return dict(id=sid, label=label, a=disp(a) if a else None, b=disp(b) if b else None, wa=wa, wb=wb_, g=len(games),
                    games=[g['id'] for g in sorted(games, key=lambda g: snum(g['id'].split('-G')[-1]))],
                    done=bool(win), winner=disp(win) if win else None, _win=win, _lose=(b if win == a else a) if win else None,
                    stages=stages)
    def bracket(seeds, pre, names, stages_sf, stage_f):
        if len(seeds) >= 4:
            s1 = series(pre + 'SF1', names[0], stages_sf, seeds[0], seeds[3])
            s2 = series(pre + 'SF2', names[1], stages_sf, seeds[1], seeds[2])
            f = series(pre + 'F', names[2], [stage_f], s1['_win'], s2['_win'])
            return [s1, s2, f]
        if len(seeds) == 3:
            s2 = series(pre + 'SF2', names[1], stages_sf, seeds[1], seeds[2])
            return [s2, series(pre + 'F', names[2], [stage_f], seeds[0], s2['_win'])]
        if len(seeds) == 2: return [series(pre + 'F', names[2], [stage_f], seeds[0], seeds[1])]
        return []
    W = bracket(tbl[:half][:4], 'W', ['Semi-final 1 · Winners', 'Semi-final 2 · Winners', 'Final · Winners'], ['Semifinal'], 'Final')
    L = bracket(tbl[half:][:4], 'L', ['Consolation semi-final 1 · Losers', 'Consolation semi-final 2 · Losers', '5th place final · Losers'],
                ['Consolation SF'], '5th Place')
    champ = W[-1]['winner'] if W and W[-1]['done'] else None
    stray = [g['id'] for g in po if g['id'] not in used]
    for s in W + L: s.pop('_win'); s.pop('_lose')
    return dict(started=bool(po), projected=not reg_done and not po, regular_done=reg_done,
                seeds=[disp(t) for t in tbl], winners=W, losers=L, champion=champ, unmatched=stray)
PLAYOFFS = {s: playoffs(s) for s in SEASONS if [g for g in results if g['season'] == s]}

# ---------- season phase ----------
cur_res = [g for g in results if g['season'] == CUR]
cur_po = PLAYOFFS.get(CUR)
if not cur_res: phase = 'preseason'
elif cur_po and cur_po['champion'] and all(s['done'] for s in cur_po['winners'] + cur_po['losers']): phase = 'complete'
elif cur_po and cur_po['started']: phase = 'playoffs'
else: phase = 'regular'
reg_weeks = sorted({g['week'] for g in cur_res if g['stage'] == 'Regular'})

# ---------- moves ----------
moves = [dict(s=clean(r[0]), w=int(num(r[1])), type=clean(r[2]), text=clean(r[3]))
         for r in sheet.rows(wb, 'Moves') if r and clean(r[0]).startswith('S') and clean(r[3])]
moves += admin.get('transactions', [])
moves.sort(key=lambda m: (snum(m['s']), m['w']), reverse=True)

# ---------- draft board + pool ----------
dp_ws = wb['Draft Picks']
DRAFT_S = 'S%d' % snum(dp_ws['A2'].value or dp_ws['B2'].value) if snum(dp_ws['A2'].value or dp_ws['B2'].value) else CUR
entry_seasons = sorted({clean(r[9]) for r in de_rows if clean(r[9]).startswith('S')}, key=snum)
SIGNUP_S = entry_seasons[-1] if entry_seasons else NEXT
draft_picks = []
for r in sheet.rows(wb, 'Draft Picks'):
    if isinstance(r[0], (int, float)) and clean(r[1]):
        draft_picks.append(dict(rd=int(r[0]), orig=disp(tname(r[1])), owner=disp(tname(r[2])) if clean(r[2]) else '',
                                player=ent(r[3]) if clean(r[3]) else '', held=disp(tname(r[4])) if clean(r[4]) else disp(tname(r[1])),
                                status=clean(r[5]) or 'Available'))
if snum(DRAFT_S) < snum(SIGNUP_S) or (not any(d['player'] for d in draft_picks) and DRAFT_S not in admin.get('draft_order_confirmed', [])):
    # Draft Picks tab still holds an older draft, or the order is not confirmed yet (admin.json draft_order_confirmed): show the sign-up season's board from registered teams (order to be confirmed)
    DRAFT_S = SIGNUP_S
    draft_picks = [dict(rd=rd, orig=disp(t), owner='', player='', held=disp(t), status='Available')
                   for rd in range(1, PICKS_PER_TEAM + 1) for t in (CUR_TEAMS if SIGNUP_S == CUR else gm_teams(SIGNUP_S))]
    draft_note = 'Draft order to be confirmed'
else:
    draft_note = ''
taken = {d['player'].lower() for d in draft_picks if d['player']}
_rate = {x['name'].lower(): x['rating'] for x in plist}
_pos = {x['name'].lower(): x['grp'] for x in plist}
pool, seen = [], set()
for r in reversed(de_rows):
    if clean(r[1]) not in ('Player', 'GM') or clean(r[9]) != DRAFT_S: continue
    tag = ent(r[2]); k = tag.lower()
    if k in seen: continue
    seen.add(k)
    if k in taken: continue
    pool.append(dict(tag=tag, pos1=clean(r[4]) or _pos.get(k, ''), pos2=clean(r[5]), platform=clean(r[6]),
                     rating=_rate.get(k), new=k not in _rate or k in {x['name'].lower() for x in plist if not x['games'] and x['team'] != 'Free Agent'}))
pool.sort(key=lambda x: (x['rating'] is None, -(x['rating'] or 0), x['tag'].lower()))
draft = dict(season=DRAFT_S, label=f'Season {snum(DRAFT_S)} draft', header=clean(dp_ws['A2'].value), note=draft_note,
             teams=list(dict.fromkeys(d['orig'] for d in draft_picks)), picks=draft_picks,
             made=sum(1 for d in draft_picks if d['player']), total=len(draft_picks), free_agents=len(pool))
picks = collections.Counter()
for d in draft_picks: picks[d['held']] += 0 if d['player'] else 1

# next season: registered teams start at zero in a pre-season table
nxt = None
if NEXT not in SEASONS and phase != 'preseason':
    nteams = gm_teams(NEXT)
    nxt = dict(s=NEXT, teams=[disp(t) for t in nteams], standings=standings('__none__', nteams))

# ---------- league numbers / history / trophies ----------
def league_numbers(season):
    gs = [g for g in results if g['season'] == season and g['stage'] == 'Regular']
    ids = {r['gid'] for r in allrows}
    played = [g for g in gs if g['hs'] + g['as_'] != 1 or g['id'] in ids]
    goals = sum(g['hs'] + g['as_'] for g in played)
    big = max(played, key=lambda g: abs(g['hs'] - g['as_']), default=None)
    return dict(games=len(gs), goals=goals, gpg=round(goals / len(played), 1) if played else 0,
                ot=sum(1 for g in gs if g['dec'] in ('OT', 'SO')), forfeits=len(gs) - len(played),
                big=dict(home=disp(big['home']), away=disp(big['away']), hs=big['hs'], as_=big['as_'], id=big['id']) if big else None)

history = json.loads(json.dumps(admin.get('history', {})))
for s, po in PLAYOFFS.items():
    if po['champion']:
        h = history.setdefault(s, {})
        if not h.get('champion'): h['champion'] = po['champion']
        h.setdefault('regularSeason', STAND[s][0]['team'] if STAND[s] else None)

TROPHY = collections.defaultdict(list); SEASON_WINNERS = {}
def _tro(name, k, s, label, w=None): TROPHY[name].append(dict(k=k, s=s, label=label, w=w))
def _winners(s, k, label, scores):
    if not scores: return
    top = max(scores.values())
    if top <= 0: return
    names = sorted(n for n, v in scores.items() if v == top)
    for n in names: _tro(n, k, s, label)
    SEASON_WINNERS.setdefault(s, {})[k] = dict(label=label, value=top, names=names)
for s in SEASONS:
    reg = [r for r in sk if r['season'] == s and r['stage'] == 'Regular']
    g_ = collections.Counter(); a_ = collections.Counter()
    for r in reg: g_[r['p']] += r['g']; a_[r['p']] += r['a']
    _winners(s, 'goals', 'Top goal scorer', g_)
    _winners(s, 'assists', 'Top assists', a_)
    _winners(s, 'points', 'Most points', collections.Counter({n: g_[n] + a_[n] for n in set(g_) | set(a_)}))
    pgc = collections.Counter()
    for r in sk:
        if r['season'] == s and r['stage'] != 'Regular': pgc[r['p']] += r['g']
    _winners(s, 'po_goals', 'Playoff top goal scorer', pgc)
    gp_ = collections.defaultdict(set); grs = collections.defaultdict(list)
    for r in gk:
        if r['season'] == s and r['stage'] == 'Regular': gp_[r['p']].add(r['gid']); grs[r['p']].append(r['gr'])
    _winners(s, 'goalie', 'Goalie of the season', {n: round(st.mean(v), 1) for n, v in grs.items() if len(gp_[n]) >= 6})
    for x in tots.get(s, []): _tro(x['name'], 'tots', s, 'Team of the Season')
    ch = (history.get(s) or {}).get('champion')
    if ch:
        for x in plist:
            if x['seasons'].get(s, {}).get('team') == ch: _tro(x['name'], 'champion', s, 'Champion')
for t in totw:
    for x in t['team'] + (t.get('team2') or []): _tro(x['name'], 'totw', t['s'], 'Team of the Week', t['w'])

# ---------- 6s output ----------
def six_leaders(s):
    rows = [(x['name'], x['sixes'][s]['team'], x['sixes'][s]['sk'], x['sixes'][s]['gk']) for x in plist if s in x.get('sixes', {})]
    def top(key, src='sk', n=10, rev=True, cond=lambda d: True):
        c = [(nm, tm, d[key]) for nm, tm, a, b in rows for d in [a if src == 'sk' else b] if d.get('gp') and d.get(key) is not None and cond(d)]
        c.sort(key=lambda t: (-t[2] if rev else t[2], t[0].lower())); return [dict(name=a, team=b, v=round(v, 3)) for a, b, v in c[:n]]
    return dict(G=top('g'), A=top('a'), P=top('p'), PM=top('pm'), HIT=top('hit'), BLK=top('blk'), TK=top('tk'), SVP=top('svp', 'gk'), SV=top('sv', 'gk'),
                GSAX=top('gsax', 'gk'), GV=top('gv', rev=False), FO=top('fo', cond=lambda d: d.get('fog')))
def six_out(S):
    s = S['s']; rows = [r for r in allrows if r['season'] == s]; ids = {r['gid'] for r in rows}
    done = [g for g in S['games'] if g['done']]; champ = S['bracket']['champion']
    tott = best_lineup(rows, IMPACT, slots=sixes.SLOTS) if rows else []
    if champ:
        for x in tott: _tro(x['name'], 'tott6', s, 'Team of the Tournament')
        for x in plist:
            if x.get('sixes', {}).get(s, {}).get('team') == champ: _tro(x['name'], 'champion6', s, 'Champion')
        for k, lab, f in (('goals', 'Top goal scorer', lambda r: r['g']), ('assists', 'Top assists', lambda r: r['a']), ('points', 'Most points', lambda r: r['g'] + r['a'])):
            c = collections.Counter()
            for r in S['sk']: c[r['p']] += f(r)
            _winners(s, k, lab, c)
    regs = {t['key'] for t in S['teams']}
    teams = [dict(name=disp(t['key']), gm=t['gm'], tier=t['tier'], players=t['players']) for t in S['teams']]
    teams += [dict(name=r['team'], gm='', tier='', players=[]) for r in S['table'] if r['key'] not in regs]
    return dict(s=s, name=S['name'], date=S['date'], start=S['start'], open=S['open'], league_games=S['league_games'], playoff_teams=S['playoff_teams'],
                phase='complete' if champ else 'live' if done else 'scheduled' if S['games'] else 'signup',
                rating=dict(setting=S['mult_setting'], used=round(S['mult'], 3), measured=S['measured'], after=S['after']),
                teams=teams, standings=[{k: v for k, v in r.items() if k != 'key'} for r in S['table']],
                games=[dict(g, home=disp(g['home']), away=disp(g['away']), forfeit=bool(g['done'] and g['hs'] + g['as_'] == 1 and g['id'] not in ids)) for g in S['games']],
                bracket=S['bracket'], leaders=six_leaders(s), tott=tott)
_keys6 = sorted(SIX, key=lambda s: snum(s[1:]))
six_data = dict(current=_keys6[-1], seasons={s: six_out(SIX[s]) for s in _keys6}, matched=[dict(typed=a, player=b) for a, b in MATCH6]) if SIX else None
for x in plist: x['trophies'] = TROPHY.get(x['name'], [])

out = dict(
    formats=admin.get('formats', {}), ability_rules=admin.get('ability_rules'), entry_url=admin.get('entry_url', ''),
    kits=admin.get('kits', {}), trophies=SEASON_WINNERS, league={s: league_numbers(s) for s in SEASONS},
    updated=datetime.date.today().isoformat(), built_at=datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
    current=CUR, next=nxt, phase=phase, week=last4[1] if last4[0] == CUR else (reg_weeks[-1] if reg_weeks else 0),
    reg_week=reg_weeks[-1] if reg_weeks else 0, rating_week=rating_week,
    teams=[disp(t) for t in CUR_TEAMS], roster_tbc=ROSTER_TBC if phase == 'preseason' else [], standings={s: STAND[s] for s in SEASONS},
    results=[dict(id=g['id'], s=g['season'], w=g['week'], home=disp(g['home']), hs=g['hs'], away=disp(g['away']), as_=g['as_'],
                  dec=g['dec'], stage=g['stage'], forfeit=(g['hs'] + g['as_'] == 1 and g['id'] not in {r['gid'] for r in allrows}))
             for g in results],
    fixtures=fixtures, playoffs=PLAYOFFS, sixes=six_data,
    leaders={**{s: leaders(s) for s in SEASONS + ['ALL']}, **{s + '-PO': leaders(s + '-PO') for s in PLAYOFFS if PLAYOFFS[s]['started']}},
    players=plist, totw=totw, tots=tots, topo=topo, risers=risers, fallers=fallers, power=power,
    moves=moves, picks=dict(picks), history=history, draft=draft, pool=pool,
    discord=admin.get('discord', 'https://discord.gg/Ta8H2gxk9n'), warnings=WARN,
    matched=[dict(typed=a, player=b) for a, b in MATCHED])
os.makedirs(os.path.dirname(OUT) or '.', exist_ok=True)
json.dump(out, open(OUT, 'w'), separators=(',', ':'), ensure_ascii=False)
print(f"built {OUT}: {len(plist)} players, {sum(1 for x in plist if x['rating'])} rated, {len(results)} results, "
      f"phase {phase}, rating week {rating_week}, pool {len(pool)}")
