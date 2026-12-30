#!/usr/bin/env python3
"""CEHL Discord poster.

  discord_sync.py push OLD_REF NEW_REF [--dry-run]
      Posts results and draft picks that are new between two commits of data.json.
  discord_sync.py scheduled [--dry-run]
      Sends dated text posts from .github/discord-scheduled.json whose date has arrived (up to 2 days late),
      once each; posted ids are recorded in .github/discord-state.json.
  discord_sync.py queue [--dry-run]
      Sends the one-off posts listed in .github/discord-queue.json, then empties it.
      An item with "text" posts that text with its card graphic attached (no embed).
  discord_sync.py weekly totw|fixtures|news [--dry-run]
      Posts Team of the Week (Mondays), the league spotlight (Wednesdays) or the
      coming week's fixtures (Fridays).
      Skips if that week was already posted (state kept in .github/discord-state.json).

Each post is a Discord embed with a graphic rendered from the website's hidden
#card/... page (needs a local server on SITE, default http://localhost:8765/).
6s graphics can be queued as cards: x/f fixtures, x/s table, x/b bracket, x/t Team of the Tournament.
Webhooks come from env vars, never from the repo:
  DISCORD_WEBHOOK_RESULTS, DISCORD_WEBHOOK_DRAFT (falls back to results),
  DISCORD_WEBHOOK_AWARDS, DISCORD_WEBHOOK_NEWS, DISCORD_WEBHOOK_FIXTURES,
  DISCORD_WEBHOOK_NEWS_CZECH

Every NEWS post is repeated in Czech on DISCORD_WEBHOOK_NEWS_CZECH. Queued and scheduled NEWS items need the Czech
text in "text_cs" (and "image_cs" if the graphic has a Czech version); the weekly spotlight is translated by czech.py.
"""
import json, os, subprocess, sys, time, uuid, urllib.request, urllib.error, colorsys

SITE = os.environ.get("SITE", "http://localhost:8765/")
STATE = ".github/discord-state.json"
STAGE = {"Semifinal": "Winners semi-final", "Final": "Winners final",
         "Consolation SF": "Losers semi-final", "5th Place": "5th place final"}
SEASON = lambda s: "6s Season " + s[2:] if s and s.startswith("6S") else "Season " + s[1:] if s and s[0] == "S" else s

# ---------- data helpers ----------
def load(ref):
    try:
        return json.loads(subprocess.check_output(["git", "show", f"{ref}:data.json"], stderr=subprocess.DEVNULL))
    except Exception:
        return None

def colour(team, kits):
    k = (kits or {}).get(team)
    if k and str(k.get("body", "")).startswith("#"):
        return int(k["body"][1:7], 16)
    h = 7
    for ch in team:
        h = (h * 31 + ord(ch)) & 0xFFFFFFFF
    r, g, b = colorsys.hls_to_rgb((h % 360) / 360, .42, .58)
    return (round(r * 255) << 16) | (round(g * 255) << 8) | round(b * 255)

def ordinal(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1:'st',2:'nd',3:'rd'}.get(n % 10,'th')}"

def history_lines(name, d):
    p = next((x for x in d.get("players", []) if x["name"].lower() == name.lower()), None)
    if not p:
        return ["New to the CEHL. No previous league games."]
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

MUTE = ".github/discord-mute.json"   # game ids that are never posted to the results channel (Lee's word)
def muted():
    return set(json.load(open(MUTE)).get("games", [])) if os.path.exists(MUTE) else set()

def new_games(old, new):
    quiet = muted()
    seen = {r["id"]: (r["hs"], r["as_"], r.get("dec")) for r in (old or {}).get("results", [])}
    return [r for r in new.get("results", []) if r["id"] not in quiet and seen.get(r["id"]) != (r["hs"], r["as_"], r.get("dec"))]

def group(games):
    out = {}
    for g in games:
        key = (g["s"], g.get("stage") or "Regular", g["w"], tuple(sorted([g["home"], g["away"]])))
        out.setdefault(key, []).append(g)
    return list(out.values())

def series_post(games, d):
    a, b = games[0]["home"], games[0]["away"]
    wa = sum(1 for g in games if (g["hs"] > g["as_"]) == (g["home"] == a))
    wb = len(games) - wa
    win, lose = (a, b) if wa >= wb else (b, a)
    if wa == wb: title = f"{a} and {b} split the series"
    elif len(games) == 1: title = f"{win} take the win over {lose}"
    elif min(wa, wb) == 0: title = f"{win} sweep {lose}"
    else: title = f"{win} win the series over {lose}"
    g0 = games[0]; stage = g0.get("stage") or "Regular"
    lines = [f"**{g['home']}** {g['hs']}–{g['as_']} **{g['away']}**" + (f" ({g['dec']})" if g.get("dec") and g["dec"] != "REG" else "")
             + (" · forfeit" if g.get("forfeit") and stage == "Regular" else "") for g in games]
    desc = "\n".join(lines)
    st = {r["team"]: r for r in d.get("standings", {}).get(g0["s"], [])}
    if stage == "Regular" and win in st and lose in st:
        desc += f"\n\n{win} sit {ordinal(st[win]['rank'])} on {st[win]['pts']} pts · {lose} {ordinal(st[lose]['rank'])} on {st[lose]['pts']} pts"
    return dict(card="r/" + ",".join(g["id"] for g in games), title=f"🚨 FINAL | {title}", description=desc,
                color=colour(win, d.get("kits")),
                footer=f"{SEASON(g0['s'])} · {STAGE.get(stage, 'Match week ' + str(g0['w']))} · " + ", ".join(g["id"] for g in games))

def six_games(d):
    return {g["id"]: (g, x) for x in (((d or {}).get("sixes") or {}).get("seasons") or {}).values() for g in x["games"] if g["done"]}

def new_six(old, new):
    """6s games whose score is new or changed. Each is a single game, so each gets its own post."""
    seen = {k: (g["hs"], g["as_"], g["dec"]) for k, (g, _) in six_games(old).items()}
    return [v for k, v in six_games(new).items() if seen.get(k) != (v[0]["hs"], v[0]["as_"], v[0]["dec"])]

def six_post(g, x, d):
    win, lose = (g["home"], g["away"]) if g["hs"] > g["as_"] else (g["away"], g["home"])
    stage = {"Quarterfinal": "Quarter-final", "Semifinal": "Semi-final"}.get(g["stage"], g["stage"])
    st = {r["team"]: r for r in x["standings"]}
    title = {"Regular": f"{win} beat {lose}", "Final": f"{win} are the {x['name']} champions"}.get(g["stage"], f"{win} knock out {lose}")
    desc = f"**{g['home']}** {g['hs']}–{g['as_']} **{g['away']}**" + (f" ({g['dec']})" if g["dec"] != "REG" else "") + (" · forfeit" if g["forfeit"] else "")
    if g["stage"] == "Regular" and win in st and lose in st:
        desc += f"\n\n{win} sit {ordinal(st[win]['rank'])} on {st[win]['pts']} pts · {lose} {ordinal(st[lose]['rank'])} on {st[lose]['pts']} pts"
    return dict(card="x/r/" + g["id"], title=("🏆 " if g["stage"] == "Final" else "🚨 FINAL SCORE | ") + title, description=desc, color=colour(win, d.get("kits")),
                footer=f"{x['name']} · {'League round ' + str(g['r']) if g['stage'] == 'Regular' else stage} · {g['id']}")

def new_picks(old, new):
    op = ((old or {}).get("draft") or {}).get("picks", [])
    live = json.load(open("draft-live.json")) if os.path.exists("draft-live.json") else {}   # already announced by the live draft
    said = {x["player"] for x in live.get("picks", [])} if live.get("season") == (new.get("draft") or {}).get("season") else set()
    out = []
    for i, pk in enumerate((new.get("draft") or {}).get("picks", [])):
        prev = op[i]["player"] if i < len(op) else ""
        if pk.get("player") and pk["player"] != prev and pk["player"] not in said:
            out.append((i + 1, pk))
    return out

def pick_post(num, pk, d):
    team = pk.get("held") or pk.get("orig")
    lab = (d.get("draft") or {}).get("label", "Draft")
    return dict(card=f"p/{num}", title=f"📣 PICK {num} | {team} select {pk['player']}",
                description="\n".join(history_lines(pk["player"], d)), color=colour(team, d.get("kits")),
                footer=f"{lab} · Round {pk['rd']}, pick {num}")

# ---------- rendering ----------
class Cards:
    def __enter__(self):
        from playwright.sync_api import sync_playwright
        self.pw = sync_playwright().start()
        self.browser = self.pw.chromium.launch()
        return self
    def render(self, card):
        pg = self.browser.new_page(viewport={"width": 1200, "height": 675})
        try:
            pg.goto(SITE + "#card/" + card)
            pg.wait_for_selector("#cardroot[data-ready]", timeout=20000)
            pg.wait_for_timeout(500)
            meta = pg.evaluate("window.CARD_META || null")
            if meta and meta.get("skip"):
                return None, meta
            return pg.screenshot(type="png"), meta
        finally:
            pg.close()
    def __exit__(self, *a):
        self.browser.close(); self.pw.stop()

# ---------- posting ----------
def post_text(url, user, text):
    body = json.dumps({"username": user, "content": text[:2000], "allowed_mentions": {"parse": []}}).encode()
    for _ in range(5):
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "User-Agent": "CHL-discord-bot"})
        try:
            urllib.request.urlopen(req, timeout=30); return
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(float(json.loads(e.read() or b"{}").get("retry_after", 2)) + .5); continue
            raise RuntimeError(f"Discord HTTP {e.code}: {e.read()[:300]!r}")
    raise RuntimeError("Discord kept rate-limiting")

def post(url, user, embed, png, mention=False):
    if png:
        embed = dict(embed, image={"url": "attachment://card.png"})
    payload = json.dumps({"username": user, "embeds": [embed], "allowed_mentions": {"parse": ["everyone"] if mention else []},
                          **({"content": "@everyone"} if mention else {})})
    bnd = uuid.uuid4().hex
    body = (f"--{bnd}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\nContent-Type: application/json\r\n\r\n{payload}\r\n").encode()
    if png:
        body += f"--{bnd}\r\nContent-Disposition: form-data; name=\"files[0]\"; filename=\"card.png\"\r\nContent-Type: image/png\r\n\r\n".encode() + png + b"\r\n"
    body += f"--{bnd}--\r\n".encode()
    for _ in range(5):
        req = urllib.request.Request(url, data=body, headers={"Content-Type": f"multipart/form-data; boundary={bnd}", "User-Agent": "CHL-discord-bot"})
        try:
            urllib.request.urlopen(req, timeout=30); time.sleep(1); return
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(float(json.loads(e.read() or b"{}").get("retry_after", 2)) + .5); continue
            raise RuntimeError(f"Discord HTTP {e.code}: {e.read()[:300]!r}")
    raise RuntimeError("Discord kept rate-limiting")

def send(url, user, content, embeds, pngs, mention=False):
    """One Discord message: optional text, up to 10 embeds, each with its own image."""
    for i, png in enumerate(pngs):
        if png and i < len(embeds): embeds[i] = dict(embeds[i], image={"url": f"attachment://card{i}.png"})
    payload = {"username": user, "allowed_mentions": {"parse": ["everyone"] if mention else []}}
    if content: payload["content"] = content[:2000]
    if embeds: payload["embeds"] = embeds[:10]
    bnd = uuid.uuid4().hex
    body = (f"--{bnd}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\nContent-Type: application/json\r\n\r\n{json.dumps(payload)}\r\n").encode()
    for i, png in enumerate(pngs):
        if png:
            body += f"--{bnd}\r\nContent-Disposition: form-data; name=\"files[{i}]\"; filename=\"card{i}.png\"\r\nContent-Type: image/png\r\n\r\n".encode() + png + b"\r\n"
    body += f"--{bnd}--\r\n".encode()
    for _ in range(5):
        req = urllib.request.Request(url, data=body, headers={"Content-Type": f"multipart/form-data; boundary={bnd}", "User-Agent": "CHL-discord-bot"})
        try:
            urllib.request.urlopen(req, timeout=60); return
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(float(json.loads(e.read() or b"{}").get("retry_after", 2)) + .5); continue
            raise RuntimeError(f"Discord HTTP {e.code}: {e.read()[:300]!r}")
    raise RuntimeError("Discord kept rate-limiting")

CZ_FAILED = "/tmp/czech_failed"   # the workflows end with a red cross if this file exists
def send_czech(text, pngs, mention, dry, what):
    """Repeat a NEWS post in the Czech news channel. Never raises: the English post is already out and must be recorded."""
    url = os.environ.get("DISCORD_WEBHOOK_NEWS_CZECH", "")
    try:
        if not text: raise ValueError("no Czech text")
        content = ("@everyone\n" if mention else "") + text
        if len(content) > 2000: raise ValueError(f"Czech text is {len(content)} characters, over 2,000")
        if dry or not url:
            print(f"--- [NEWS_CZECH] {what} {'(no webhook set)' if not url else ''}"); print(content); print(f"  ({len(content)} chars, {len(pngs)} image(s))")
            if dry: return
            raise ValueError("DISCORD_WEBHOOK_NEWS_CZECH is not set")
        send(url, "CEHL News", content, [], pngs, mention); print(f"Posted {what} to NEWS_CZECH")
    except Exception as e:
        print(f"::error::Czech news post not sent ({what}): {type(e).__name__}: {e}")
        if not dry: open(CZ_FAILED, "a").write(f"{what}: {e}\n")

def czech_spotlight(text):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import czech
    return czech.spotlight(text)

QUEUE = ".github/discord-queue.json"
HOOKS = {"RESULTS": ("DISCORD_WEBHOOK_RESULTS", "CEHL Results"), "DRAFT": ("DISCORD_WEBHOOK_DRAFT", "CEHL Draft"),
         "AWARDS": ("DISCORD_WEBHOOK_AWARDS", "CEHL Awards"), "NEWS": ("DISCORD_WEBHOOK_NEWS", "CEHL News"),
         "FIXTURES": ("DISCORD_WEBHOOK_FIXTURES", "CEHL Fixtures")}

SCHED = ".github/discord-scheduled.json"; STATE = ".github/discord-state.json"
def run_scheduled(dry):
    import datetime as _dt
    if not os.path.exists(SCHED): print("No schedule"); return
    items = json.load(open(SCHED)).get("items", [])
    st = json.load(open(STATE)) if os.path.exists(STATE) else {}
    done = set(st.get("scheduled", []))
    today = _dt.datetime.now(_dt.timezone.utc).date()
    due = [it for it in items if it["id"] not in done and 0 <= (today - _dt.date.fromisoformat(it["date"])).days <= 2]
    if not due: print("Nothing due", today); return
    for it in due:
        env_name, user = HOOKS[it["hook"]]; url = os.environ.get(env_name, "")
        content = (("@everyone\n" if it.get("mention") else "") + it["text"])[:2000]
        if dry or not url:
            print(f"--- [{it['hook']}] {it['id']} {'(no webhook set)' if not url else ''}"); print(content)
            if dry and it["hook"] == "NEWS": send_czech(it.get("text_cs"), [], bool(it.get("mention")), dry, it["id"])
            continue
        send(url, user, content, [], [], bool(it.get("mention"))); print("Posted", it["id"])
        done.add(it["id"])
        if it["hook"] == "NEWS": send_czech(it.get("text_cs"), [], bool(it.get("mention")), dry, it["id"])
    if not dry:
        st["scheduled"] = sorted(done); json.dump(st, open(STATE, "w"), indent=1)

def run_queue(dry):
    if not os.path.exists(QUEUE): print("No queue"); return
    q = json.load(open(QUEUE)); items = q.get("items", [])
    if not items: print("Queue empty"); return
    for it in items:   # checked before anything is sent
        if it["hook"] in ("NEWS", "NEWS_CZECH") and not it.get("text_cs"): raise SystemExit("A NEWS item has no Czech text (text_cs)")
    d = json.load(open("data.json")); mention = bool(q.get("mention")); gap = int(q.get("gap_seconds", 0))
    with Cards() as cards:
        for n, it in enumerate(items):
            if it["hook"] == "NEWS_CZECH":   # Czech channel only
                img = it.get("image_cs") or it.get("image")
                send_czech(it["text_cs"], [open(img, "rb").read()] if img else [], mention, dry, f"item {n+1}/{len(items)}"); continue
            env_name, user = HOOKS[it["hook"]]
            url = os.environ.get(env_name, "")
            content, embeds, pngs = ("@everyone" if mention else ""), [], []
            if it["type"] == "results":
                for ids in it["series"]:
                    gs = [r for i in ids for r in d["results"] if r["id"] == i]
                    sp = series_post(gs, d); png, _ = cards.render(sp["card"])
                    embeds.append({"title": sp["title"][:256], "description": sp["description"][:3900], "color": sp["color"], "footer": {"text": sp["footer"]}}); pngs.append(png)
                if it.get("intro"): content = (content + "\n" + it["intro"]).strip()
            elif it["type"] == "image":
                # one-off announcement with a ready-made graphic stored in the repo
                content = ((content + "\n") if content else "") + it["text"]
                if len(content) > 2000: raise SystemExit("Post is over 2,000 characters")
                pngs.append(open(it["image"], "rb").read())
            else:
                png, meta = cards.render(it["card"])
                if not meta or meta.get("skip"): print("Nothing to post for", it); continue
                if it.get("text"):
                    # one-off announcement: our own text, the card graphic attached underneath
                    content = (((content + "\n") if content else "") + it["text"])[:2000]; pngs.append(png)
                elif meta.get("text"):
                    content = ((content + "\n") if content else "") + meta["text"]
                    if len(content) > 2000: content = content[:2000]
                else:
                    embeds.append({"title": meta["title"][:256], "description": meta["description"][:3900], "color": meta["color"], "footer": {"text": meta["footer"]}}); pngs.append(png)
            if dry or not url:
                print(f"--- [{it['hook']}] {'(no webhook set)' if not url else ''}"); print(content); print(json.dumps(embeds, ensure_ascii=False, indent=1)[:1500])
                for i, p in enumerate(pngs):
                    if p: fn = f"/tmp/queue_{n}_{i}.png"; open(fn, "wb").write(p); print("  image:", fn)
            else:
                send(url, user, content, embeds, pngs, mention); print(f"Posted item {n+1}/{len(items)} to {it['hook']}")
            if it["hook"] == "NEWS" and (dry or url):
                send_czech(it["text_cs"], [open(it["image_cs"], "rb").read()] if it.get("image_cs") else [p for p in pngs if p], mention, dry, f"item {n+1}/{len(items)}")
            if n < len(items) - 1 and gap and not dry:
                print(f"Waiting {gap}s"); time.sleep(gap)
    if not dry:
        json.dump({"items": []}, open(QUEUE, "w"), indent=1)

def emit(items, url, user, dry, cards):
    for it in items:
        png, meta = cards.render(it["card"]) if cards else (None, None)
        embed = {"title": it["title"][:256], "description": it["description"][:3900], "color": it["color"], "footer": {"text": it["footer"][:2000]}}
        if dry or not url:
            print(json.dumps(embed, ensure_ascii=False, indent=1))
            if png:
                fn = f"/tmp/discord_{it['card'].replace('/','_').replace(',','_')[:60]}.png"; open(fn, "wb").write(png); print("  image:", fn)
        else:
            post(url, user, embed, png)
    return len(items)

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry = "--dry-run" in sys.argv
    nocards = "--no-cards" in sys.argv
    env = os.environ.get
    if not args:
        print(__doc__); return
    mode = args[0]
    if mode == "queue":
        run_queue(dry); return
    if mode == "scheduled":
        run_scheduled(dry); return
    if mode == "push":
        old, new = load(args[1]), load(args[2])
        if new is None: print("No data.json at new revision"); return
        if old is None: print("No previous data.json: not posting the whole history"); return
        res = [series_post(g, new) for g in group(new_games(old, new))] + [six_post(g, x, new) for g, x in new_six(old, new)]
        picks = [pick_post(n, pk, new) for n, pk in new_picks(old, new)]
        if len(res) > 20 or len(picks) > 40:
            print(f"{len(res)} series / {len(picks)} picks changed at once: looks like a rebuild, not posting"); return
        if not res and not picks: print("Nothing new to post"); return
        rurl = env("DISCORD_WEBHOOK_RESULTS", ""); durl = env("DISCORD_WEBHOOK_DRAFT", "") or rurl
        cm = None if nocards else Cards()
        with (cm or open(os.devnull)) as cards:
            cards = cm and cards
            n1 = emit(res, rurl, "CEHL Results", dry, cards)
            n2 = emit(picks, durl, "CEHL Draft", dry, cards)
        print(f"{'Would post' if dry else 'Posted'} {n1} results, {n2} picks")
    elif mode == "weekly":
        kind = args[1]
        KINDS = {"totw": ("t", "DISCORD_WEBHOOK_AWARDS", "CEHL Awards"), "news": ("n", "DISCORD_WEBHOOK_NEWS", "CEHL News"),
                 "fixtures": ("f", "DISCORD_WEBHOOK_FIXTURES", "CEHL Fixtures")}
        card, hook, user = KINDS[kind]
        url = env(hook, "")
        state = json.load(open(STATE)) if os.path.exists(STATE) else {}
        with Cards() as cards:
            png, meta = cards.render(card)
        if not meta or meta.get("skip"):
            print(f"No {kind} to post"); return
        if state.get(kind) == meta["key"] and "--force" not in sys.argv:
            print(f"{kind} {meta['key']} already posted"); return
        if meta.get("text"):
            if dry or not url:
                print(meta["text"]); print(f"  ({len(meta['text'])} chars, text only)")
                if kind == "news" and dry: send_czech(czech_spotlight(meta["text"]), [], False, dry, "spotlight " + meta["key"])
                return
            post_text(url, user, meta["text"])
            if kind == "news":
                try: cz = czech_spotlight(meta["text"])
                except Exception as e: cz = None; print(f"::error::Spotlight line has no Czech pattern in scripts/czech.py: {e}")
                send_czech(cz, [], False, dry, "spotlight " + meta["key"])
        else:
          embed = {"title": meta["title"][:256], "description": meta["description"][:3900], "color": meta["color"], "footer": {"text": meta["footer"]}}
          if dry or not url:
            if kind == "fixtures": print("@everyone")
            print(json.dumps(embed, ensure_ascii=False, indent=1))
            open(f"/tmp/discord_{kind}.png", "wb").write(png); print("  image: /tmp/discord_" + kind + ".png")
            return
          post(url, user, embed, png, mention=(kind == "fixtures"))   # Lee, 29 Dec 2026: @everyone on the Friday fixtures post
        state[kind] = meta["key"]
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        json.dump(state, open(STATE, "w"), indent=1)
        print(f"Posted {kind} {meta['key']}")

if __name__ == "__main__":
    main()
