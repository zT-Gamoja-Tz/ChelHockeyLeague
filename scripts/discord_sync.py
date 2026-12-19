#!/usr/bin/env python3
"""Post new CHL results and draft picks to Discord.

Compares the results in data.json at two git revisions and posts any game that is
new (or whose score changed) to a Discord webhook. Games are grouped into their
home/away series so a 2-game fixture is one message.

Usage: discord_sync.py OLD_REF NEW_REF [--dry-run]
Webhooks (never commit them): DISCORD_WEBHOOK_RESULTS, and optionally
DISCORD_WEBHOOK_DRAFT for a separate draft channel (falls back to results).
"""
import json, os, subprocess, sys, time, urllib.request, urllib.error

STAGE = {"Semifinal": "Winners semi-final", "Final": "Winners final",
         "Consolation SF": "Losers semi-final", "5th Place": "5th place final"}
SEASON = lambda s: "Season " + s[1:] if s and s[0] == "S" else s

def load(ref):
    try:
        raw = subprocess.check_output(["git", "show", f"{ref}:data.json"], stderr=subprocess.DEVNULL)
        return json.loads(raw)
    except Exception:
        return None

def colour(team, kits):
    k = (kits or {}).get(team)
    if k and k.get("body", "").startswith("#"):
        return int(k["body"][1:7], 16)
    # same hue formula as the website's placeholder team colours: hsl(h 58% 42%)
    import colorsys
    h = 7
    for ch in team:
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    r, g, b = colorsys.hls_to_rgb((h % 360) / 360, .42, .58)
    return (round(r * 255) << 16) | (round(g * 255) << 8) | round(b * 255)

def headline(win, lose, games):
    w = sum(1 for g in games if g["_w"] == win)
    if len(games) == 1:
        return f"{win} take the win over {lose}"
    if w == len(games):
        return f"{win} sweep {lose}"
    return f"{win} and {lose} split the series"

def series_message(games, d):
    a, b = games[0]["home"], games[0]["away"]
    for g in games:
        g["_w"] = g["home"] if g["hs"] > g["as_"] else g["away"]
    wa = sum(1 for g in games if g["_w"] == a); wb = len(games) - wa
    win, lose = (a, b) if wa >= wb else (b, a)
    g0 = games[0]
    stage = g0.get("stage") or "Regular"
    label = STAGE.get(stage, f"Match week {g0['w']}")
    lines = []
    for g in games:
        tag = f" ({g['dec']})" if g.get("dec") and g["dec"] != "REG" else ""
        ff = " · forfeit" if g.get("forfeit") and stage == "Regular" else ""
        lines.append(f"**{g['home']}** {g['hs']}–{g['as_']} **{g['away']}**{tag}{ff}")
    title = headline(win, lose, games) if wa != wb else f"{a} and {b} split the series"
    desc = "\n".join(lines)
    st = {r["team"]: r for r in d.get("standings", {}).get(g0["s"], [])}
    if stage == "Regular" and win in st and lose in st:
        desc += f"\n\n{win} sit {ordinal(st[win]['rank'])} on {st[win]['pts']} pts · {lose} {ordinal(st[lose]['rank'])} on {st[lose]['pts']} pts"
    return {"title": f"🚨 FINAL | {title}"[:256], "description": desc[:3800],
            "color": colour(win, d.get("kits")),
            "footer": {"text": f"{SEASON(g0['s'])} · {label} · " + ", ".join(g["id"] for g in games)}}

def ordinal(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1:'st',2:'nd',3:'rd'}.get(n % 10,'th')}"

def history_lines(name, d):
    p = next((x for x in d.get("players", []) if x["name"].lower() == name.lower()), None)
    if not p:
        return ["New to the CHL. No previous league games."]
    out = []
    for s, v in sorted((p.get("seasons") or {}).items()):
        sk, gk = v.get("sk") or {}, v.get("gk") or {}
        bits = []
        if sk.get("gp"):
            bits.append(f"{sk['gp']} GP · {int(sk.get('g',0))}G {int(sk.get('a',0))}A {int(sk.get('p',0))}P")
        if gk.get("gp"):
            sv = gk.get("svp"); gx = gk.get("gsax")
            bits.append(f"{gk['gp']} GP in goal" + (f" · {sv:.3f} SV%".replace("0.", ".", 1) if sv is not None else "") + (f" · {gx:+.1f} GSAx" if gx is not None else ""))
        if bits:
            out.append(f"**{SEASON(s)}** · {v.get('team') or 'Free agent'} · " + " · ".join(bits))
    if p.get("rating") is not None:
        out.append(f"Rating **{p['rating']}** · {p.get('pos','')}")
    tro = p.get("trophies") or []
    if tro:
        cnt = {}
        for t in tro: cnt[t["label"]] = cnt.get(t["label"], 0) + 1
        out.append("🏆 " + ", ".join(f"{k} ×{v}" if v > 1 else k for k, v in cnt.items()))
    return out or ["Signed up before but no league games recorded yet."]

def new_picks(old, new):
    op = (old or {}).get("draft", {}).get("picks", []) if old else []
    npk = new.get("draft", {}).get("picks", [])
    out = []
    for i, pk in enumerate(npk):
        prev = op[i]["player"] if i < len(op) else ""
        if pk.get("player") and pk["player"] != prev:
            out.append((i + 1, pk))
    return out

def pick_message(num, pk, d):
    team = pk.get("held") or pk.get("orig")
    lab = new_label = d.get("draft", {}).get("label", "Draft")
    return {"title": f"📣 PICK {num} | {team} select {pk['player']}"[:256],
            "description": "\n".join(history_lines(pk["player"], d))[:3800],
            "color": colour(team, d.get("kits")),
            "footer": {"text": f"{lab} · Round {pk['rd']}, pick {num}"}}

def new_games(old, new):
    seen = {} if not old else {r["id"]: (r["hs"], r["as_"], r.get("dec")) for r in old.get("results", [])}
    return [r for r in new.get("results", []) if seen.get(r["id"]) != (r["hs"], r["as_"], r.get("dec"))]

def group(games):
    out = {}
    for g in games:
        key = (g["s"], g.get("stage") or "Regular", g["w"], tuple(sorted([g["home"], g["away"]])))
        out.setdefault(key, []).append(g)
    return list(out.values())

def post(url, embeds, user="CHL"):
    body = json.dumps({"username": user, "embeds": embeds, "allowed_mentions": {"parse": []}}).encode()
    for attempt in range(5):
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "User-Agent": "CHL-results-bot"})
        try:
            urllib.request.urlopen(req, timeout=20); return
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(float(json.loads(e.read() or b"{}").get("retry_after", 2)) + .5); continue
            raise
    raise RuntimeError("Discord kept rate-limiting")

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry-run" in sys.argv
    old, new = load(args[0]), load(args[1])
    if new is None:
        print("No data.json at new revision"); return
    if old is None:
        print("No previous data.json: skipping to avoid posting the whole history"); return
    res = [series_message(g, new) for g in group(new_games(old, new))]
    picks = [pick_message(n, pk, new) for n, pk in new_picks(old, new)]
    if len(res) > 20 or len(picks) > 40:
        print(f"{len(res)} series / {len(picks)} picks changed at once: looks like a rebuild, not posting"); return
    hooks = {"results": os.environ.get("DISCORD_WEBHOOK_RESULTS", "")}
    hooks["draft"] = os.environ.get("DISCORD_WEBHOOK_DRAFT", "") or hooks["results"]
    for kind, msgs, user in (("results", res, "CHL Results"), ("draft", picks, "CHL Draft")):
        if not msgs:
            print(f"No new {kind}"); continue
        url = hooks[kind]
        for i in range(0, len(msgs), 10):
            chunk = msgs[i:i+10]
            if dry or not url:
                print(json.dumps(chunk, indent=2, ensure_ascii=False))
            else:
                post(url, chunk, user)
        print(f"{'Would post' if dry or not url else 'Posted'} {len(msgs)} {kind}")

if __name__ == "__main__":
    main()
