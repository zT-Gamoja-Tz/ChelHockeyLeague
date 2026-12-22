"""6s (6v6) tournaments. Used by build_data.py; reads the "6s ..." tabs of the season sheet.

A 6s season is its own competition with its own key ("6S3"), table, bracket, stats and team of the tournament.
It never touches the 4v4 standings, results, playoffs, leaders or Team of the Week.
What it shares with 4v4: player profiles, all-time totals, and the player rating (through the scoring multiplier).

Tabs (headings on row 4, data from row 5):
  6s Setup    one row per 6s season: Season, Name, Date, Start (CET), League games, Playoff teams,
              Scoring multiplier ("auto" or a number), Rated after (4v4 season the games follow), Sign-ups (Open/Closed)
  6s Teams    one row per registered player (the website form writes here). Discord names stay private.
  6s Games    every game. A row with no score is a fixture; type the score in and it becomes a result.
              Stage is blank for league games, else Quarterfinal / Semifinal / Final.
  6s Skaters, 6s Goalies    per-game stat rows, same column order as the 4v4 tabs. Team blank = taken from 6s Teams.
"""
import collections, datetime, re

TABS = ('6s Setup', '6s Teams', '6s Games', '6s Skaters', '6s Goalies')
PO_STAGES = ('Quarterfinal', 'Semifinal', 'Final')
STAGE_LABEL = {'Quarterfinal': 'Quarter-final', 'Semifinal': 'Semi-final', 'Final': 'Final'}
MULT_MIN, MULT_MAX = 0.5, 1.0     # "auto" can only discount 6s scoring, never boost it
SLOTS = 'CWWDDG'


def clean(s): return str(s).strip() if s is not None else ''
def num(v, d=0.0):
    try: return float(v)
    except (TypeError, ValueError): return d
def is_six(s): return clean(s).startswith('6S')
def head(ws): return {clean(c.value).lower(): i for i, c in enumerate(ws[4]) if clean(c.value)}
def table(wb, tab):
    """Rows of a tab as dicts keyed by lower-case heading; repeated headings get " 2" (Score, Score 2)."""
    if tab not in wb.sheetnames: return []
    ws = wb[tab]; keys = []; seen = collections.Counter()
    for c in ws[4]:
        k = clean(c.value).lower(); seen[k] += 1
        keys.append(k if seen[k] == 1 else f'{k} {seen[k]}')
    return [dict(zip(keys, r)) for r in ws.iter_rows(min_row=5, values_only=True) if any(clean(v) for v in r)]
def as_date(v):
    if isinstance(v, (datetime.datetime, datetime.date)): return v.strftime('%Y-%m-%d')
    return clean(v)
def as_time(v):
    if isinstance(v, (datetime.time, datetime.datetime)): return v.strftime('%H:%M')
    if isinstance(v, float) and 0 <= v < 1: m = round(v * 1440); return f'{m // 60:02d}:{m % 60:02d}'
    return clean(v)
def as_secs(v):
    if isinstance(v, datetime.time): return v.hour * 60 + v.minute     # Sheets stores mm:ss as hh:mm, as on the 4v4 tab
    x = clean(v).split(':')
    return int(x[0]) * 60 + int(x[1]) if len(x) >= 2 and x[0].isdigit() and x[1].isdigit() else 0


def load(wb, tname, pname):
    """Read the raw 6s tabs. tname/pname map typed names to the league's canonical team and player names."""
    if '6s Setup' not in wb.sheetnames: return {}
    out = {}
    for r in table(wb, '6s Setup'):
        s = clean(r.get('season'))
        if not re.fullmatch(r'6S\d+', s): continue
        out[s] = dict(s=s, name=clean(r.get('name')) or f'6s Season {s[2:]}', date=as_date(r.get('date')), start=as_time(r.get('start (cet)')),
                      league_games=int(num(r.get('league games'), 3)), playoff_teams=int(num(r.get('playoff teams'), 4)),
                      mult_setting=clean(r.get('scoring multiplier')) or 'auto', after=clean(r.get('rated after')),
                      open=clean(r.get('sign-ups')).lower() == 'open', teams=[], games=[], sk=[], gk=[])
    for r in table(wb, '6s Teams'):
        s = out.get(clean(r.get('season'))); t = tname(r.get('team')); tag = clean(r.get('gamertag'))
        if not s or not t: continue        # a row with no gamertag registers the team, roster to follow
        tm = next((x for x in s['teams'] if x['key'] == t), None)
        if not tm: tm = dict(key=t, gm='', tier='', players=[]); s['teams'].append(tm)
        if not tag:
            if clean(r.get('tier')): tm['tier'] = clean(r.get('tier'))
            continue
        gm = clean(r.get('role')).upper() == 'GM'
        if gm: tm['gm'] = pname(tag)
        if clean(r.get('tier')): tm['tier'] = clean(r.get('tier'))
        n = r.get('jersey #')
        tm['players'].append(dict(tag=pname(tag), number=int(n) if isinstance(n, (int, float)) else None, pos=clean(r.get('position')), gm=gm))
    for r in table(wb, '6s Games'):
        s = out.get(clean(r.get('season'))); gid = clean(r.get('game id'))
        if not s or not gid: continue
        hs, as_ = r.get('home score'), r.get('away score')
        done = isinstance(hs, (int, float)) and isinstance(as_, (int, float))
        s['games'].append(dict(id=gid, r=int(num(r.get('round'))), home=tname(r.get('home')), away=tname(r.get('away')),
                               hs=int(hs) if done else None, as_=int(as_) if done else None, dec=clean(r.get('decision')) or 'REG',
                               stage=clean(r.get('stage')) or 'Regular', time=as_time(r.get('time (cet)')), done=done))
    for tab, key in (('6s Skaters', 'sk'), ('6s Goalies', 'gk')):
        for r in table(wb, tab):
            gid = clean(r.get('game id')); s = out.get(gid.split('-')[0])
            if not s or not clean(r.get('gamertag')): continue
            p = pname(r['gamertag'])
            team = tname(r.get('team')) or next((t['key'] for t in s['teams'] for x in t['players'] if x['tag'] == p), '')
            g = next((g for g in s['games'] if g['id'] == gid), None)
            row = dict(gid=gid, p=p, team=team, wk=1, season=s['s'], x6=True, stage=g['stage'] if g else 'Regular')
            if key == 'sk':
                sh = r.get('sh'); pas, fo = r.get('pas%'), r.get('fo%')
                row.update(pos=clean(r.get('pos')), g=num(r.get('g')), a=num(r.get('a')), pm=num(r.get('+/-')), hit=num(r.get('hit')),
                           blk=num(r.get('blk')), tk=num(r.get('tk')), gv=num(r.get('gv')), sh=num(sh),
                           shg=num(r.get('g')) if isinstance(sh, (int, float)) else 0.0,
                           pas=pas if isinstance(pas, (int, float)) else None, fo=fo if isinstance(fo, (int, float)) else None,
                           psec=as_secs(r.get('pos 2')))
            else:
                sv, sa = num(r.get('sv')), num(r.get('sa'))
                row.update(pos='G', sv=sv, sa=sa, ga=num(r['ga']) if isinstance(r.get('ga'), (int, float)) else sa - sv)
            s[key].append(row)
    return out


def standings(S, disp, tiebreak=()):
    t = {x['key']: collections.Counter() for x in S['teams']}; form = collections.defaultdict(str)
    for g in S['games']:
        for k in (g['home'], g['away']):
            if k and g['stage'] == 'Regular': t.setdefault(k, collections.Counter())
        if not g['done'] or g['stage'] != 'Regular': continue
        for me, gf, ga in ((g['home'], g['hs'], g['as_']), (g['away'], g['as_'], g['hs'])):
            c = t[me]; c['gp'] += 1; c['gf'] += gf; c['ga'] += ga
            if gf > ga: c['w'] += 1; c['pts'] += 2; form[me] += 'W'
            elif g['dec'] in ('OT', 'SO'): c['otl'] += 1; c['pts'] += 1; form[me] += 'O'
            else: c['l'] += 1; form[me] += 'L'
    order = [x.lower() for x in tiebreak]
    rows = [dict(team=disp(k), key=k, **{x: c[x] for x in ('gp', 'w', 'l', 'otl', 'pts', 'gf', 'ga')}, gd=c['gf'] - c['ga'], form=form[k][-5:],
                 pct=round(c['pts'] / (2 * c['gp']), 3) if c['gp'] else 0) for k, c in t.items()]
    rows.sort(key=lambda r: (-r['pts'], -r['w'], -r['gd'], order.index(r['team'].lower()) if r['team'].lower() in order else 99, r['team'].lower()))
    for i, r in enumerate(rows): r['rank'] = i + 1
    return rows


def bracket(S, table, disp):
    """Single-game knockout, seeded from the league table. Teams are only placed once every league game is in."""
    lg = [g for g in S['games'] if g['stage'] == 'Regular']
    league_done = bool(lg) and all(g['done'] for g in lg)
    size = 2; cap = min(S['playoff_teams'], len(table)) if lg else S['playoff_teams']
    while size * 2 <= cap: size *= 2
    seeds = [1, 2]
    while len(seeds) < size: n = len(seeds) * 2 + 1; seeds = [x for s in seeds for x in (s, n - s)]
    # order so seeds 1 and 2 can only meet in the final
    if size == 4: seeds = [1, 4, 2, 3]
    if size == 8: seeds = [1, 8, 4, 5, 2, 7, 3, 6]
    cur = [(s, table[s - 1]['key'] if league_done and s <= len(table) else None) for s in seeds]
    rounds = []; used = set()
    stages = PO_STAGES[-{2: 1, 4: 2, 8: 3}[size]:]
    for st in stages:
        ties = []; nxt = []
        for i in range(0, len(cur), 2):
            (sa, a), (sb, b) = cur[i], cur[i + 1]
            g = next((g for g in S['games'] if g['stage'] == st and a and b and {g['home'], g['away']} == {a, b}), None)
            d = dict(id=f'{st[0]}{i // 2 + 1}', a=disp(a) if a else None, b=disp(b) if b else None, seed_a=sa, seed_b=sb,
                     sa=None, sb=None, dec='', game=None, time='', winner=None)
            win = (None, None)
            if g:
                used.add(g['id']); d.update(game=g['id'], time=g['time'])
                if g['done']:
                    x, y = (g['hs'], g['as_']) if g['home'] == a else (g['as_'], g['hs'])
                    win = (sa, a) if x > y else (sb, b)
                    d.update(sa=x, sb=y, dec=g['dec'], winner=disp(win[1]))
            ties.append(d); nxt.append(win)
        rounds.append(dict(stage=st, label=STAGE_LABEL[st], ties=ties)); cur = nxt
    stray = [g['id'] for g in S['games'] if g['stage'] != 'Regular' and g['id'] not in used and (g['home'] or g['away'])]
    return dict(size=size, seeded=league_done, rounds=rounds, champion=rounds[-1]['ties'][0]['winner'], unmatched=stray)


def multiplier(S, base_rows):
    """(used, measured). measured = 4v4 points per skater-game / 6s points per skater-game."""
    b, x = base_rows, S['sk']
    p6 = sum(r['g'] + r['a'] for r in x) / len(x) if x else 0
    p4 = sum(r['g'] + r['a'] for r in b) / len(b) if b else 0
    measured = round(p4 / p6, 3) if p6 else None
    v = num(S['mult_setting'], None)
    if v is not None: return v, measured
    return (max(MULT_MIN, min(MULT_MAX, measured)) if measured else 1.0), measured
