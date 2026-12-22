#!/usr/bin/env python3
"""Fixture list for a 6s league phase: every team plays N different opponents once.

Usage: python3 scripts/sixes_fixtures.py 6S3 --games 3 --start 20:00 "Team A" "Team B" "Team C" "Team D"
Prints tab-separated rows for the "6s Games" tab (scores blank = fixture).
Team order is shuffled from the season key, so the same teams always give the same draw.
"""
import argparse, collections, random, sys

def draw(teams, n, seed):
    t = list(teams)
    if len({x.lower() for x in t}) != len(t): raise SystemExit('A team is listed twice')
    if n >= len(t): raise SystemExit(f'{n} different opponents needs at least {n + 1} teams; there are {len(t)}')
    if len(t) % 2 and n % 2: raise SystemExit(f'{len(t)} teams cannot each play exactly {n} games ({len(t)}x{n} is odd). Use an even number of teams, or an even number of games.')
    random.Random(seed).shuffle(t)
    if len(t) % 2:                       # odd teams, even games: circulant pairing; rounds are filled so no team plays twice in one
        pairs = [(t[i], t[(i + k) % len(t)]) for k in range(1, n // 2 + 1) for i in range(len(t))]
        rounds = []
        for p in pairs:
            r = next((r for r in rounds if not {x for q in r for x in q} & set(p)), None)
            if r is None: r = []; rounds.append(r)
            r.append(p)
        return rounds
    ring = t[:]; rounds = []; home = collections.Counter()
    for _ in range(n):
        r = []
        for i in range(len(ring) // 2):
            a, b = ring[i], ring[-1 - i]
            if home[a] > home[b]: a, b = b, a
            home[a] += 1; r.append((a, b))
        rounds.append(r); ring = [ring[0], ring[-1]] + ring[1:-1]
    return rounds

if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('season'); ap.add_argument('teams', nargs='+')
    ap.add_argument('--games', type=int, default=3); ap.add_argument('--start', default='20:00')
    a = ap.parse_args(); n = 0
    print('\t'.join(['Game ID', 'Season', 'Round', 'Home', 'Score', 'Away', 'Score', 'Decision', 'Stage', 'Time (CET)']))
    for ri, r in enumerate(draw(a.teams, a.games, a.season), 1):
        for h, w in r:
            n += 1; print('\t'.join([f'{a.season}-G{n}', a.season, str(ri), h, '', w, '', '', '', a.start if ri == 1 else '']))
