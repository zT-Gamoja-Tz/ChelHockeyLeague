#!/usr/bin/env python3
"""Runs the league draft live on Discord: one name every few minutes from the start time, until every player has a team.

This repo is public, so the pick list is only stored encrypted (.github/draft/plan.enc). The key comes from the
DISCORD_WEBHOOK_DRAFT secret, so only GitHub Actions can open it. Nothing about future picks is ever printed.

  draft_live.py seal          Encrypts the plan in the repository_dispatch event (client_payload.plan)
  draft_live.py run           Waits for the start time, then calls the names. Resumes from draft-live.json if restarted
  draft_live.py check         Opens the sealed plan and renders every card without posting (prints counts only)
  draft_live.py preview FILE  Local dry run of a plan file: writes the cards and messages to /tmp/draft
"""
import datetime as dt, json, os, subprocess, sys, time
from urllib.parse import quote
sys.path.insert(0, os.path.dirname(__file__))
import discord_sync as ds

ENC, META, LIVE = ".github/draft/plan.enc", ".github/draft/meta.json", "draft-live.json"
HOOK = os.environ.get("DISCORD_WEBHOOK_DRAFT", "")
now = lambda: dt.datetime.now(dt.timezone.utc)

def crypt(data, dec=False):
    if not HOOK: raise SystemExit("DISCORD_WEBHOOK_DRAFT secret is not set")
    cmd = ["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-md", "sha256", "-a", "-A", "-pass", "env:DRAFT_KEY"] + (["-d"] if dec else ["-salt"])
    p = subprocess.run(cmd, input=data, capture_output=True, env={**os.environ, "DRAFT_KEY": "cehl-draft:" + HOOK})
    if p.returncode: raise SystemExit("Could not open the sealed plan" if dec else "Could not seal the plan")
    return p.stdout

def check_plan(plan):
    pk = plan["picks"]
    if [p["n"] for p in pk] != list(range(1, len(pk) + 1)): raise SystemExit("Pick numbers are not 1..N")
    if len({p["player"].lower() for p in pk}) != len(pk): raise SystemExit("A player appears twice in the plan")
    for p in pk:
        if not all(p.get(k) for k in ("rd", "team", "player", "line")): raise SystemExit(f"Pick {p['n']} is incomplete")
    dt.datetime.fromisoformat(plan["start"])

def git(*a, ok=False):
    p = subprocess.run(["git", *a], capture_output=True, text=True)
    if p.returncode and not ok: raise RuntimeError(f"git {a[0]}: {p.stderr[-300:]}")
    return p
def push(paths, msg):
    git("add", *paths)
    if git("diff", "--cached", "--quiet", ok=True).returncode == 0: return
    git("commit", "-qm", msg)
    for i in range(5):
        git("pull", "-q", "--rebase", ok=True)
        if git("push", "-q", "origin", "HEAD:main", ok=True).returncode == 0: return
        time.sleep(3)
    print("::warning::Could not save progress to the repo; carrying on")

def read_plan():
    meta = json.load(open(META)) if os.path.exists(META) else {}
    if not meta.get("approved"): return None
    plan = json.loads(crypt(open(ENC, "rb").read(), dec=True)); check_plan(plan)
    return plan
def read_live(season):
    d = json.load(open(LIVE)) if os.path.exists(LIVE) else {}
    return d if d.get("season") == season else {"season": season, "done": False, "picks": []}

def career(prof):
    """Career totals with playoffs, only when they differ from the regular-season lines below them."""
    c = prof.get("career") or {}; po = c.get("po") or {}
    t = lambda g, k: int(((c.get(g) or {}).get(k) or 0) + ((po.get(g) or {}).get(k) or 0))
    if not (t("sk", "gp") or t("gk", "gp")): return []
    if len(prof["seasons"]) < 2 and not any((po.get(g) or {}).get("gp") for g in ("sk", "gk")): return []
    bits = []
    if t("sk", "gp"): bits.append(f"{t('sk','gp')} GP · {t('sk','g')}G {t('sk','a')}A {t('sk','g') + t('sk','a')}P")
    if t("gk", "gp"): bits.append(f"{t('gk','gp')} GP in goal · {t('gk','sv')} saves")
    return ["**Career, playoffs included** · " + " · ".join(bits)]

def message(p, plan, d):
    label = (d.get("draft") or {}).get("label", "Draft")
    prof = next((x for x in d["players"] if x["name"].lower() == p["player"].lower() and x.get("seasons")), None)
    hist = career(prof) + ds.history_lines(p["player"], d) if prof else ["First CEHL games coming up"]
    bits = [b for b in (p.get("pos"), f"#{p['num']}" if p.get("num") else "", "Walk-On" if p.get("walkon") else "") if b]
    body = f"*{p['line']}*\n\n**{' · '.join(bits)}**" + "\n" + "\n".join(hist)
    return {"title": f"📣 PICK {p['n']} | {p['team']} select {p['player'].split('#')[0]}"[:256], "description": body[:3900],
            "color": ds.colour(p["team"], d.get("kits")), "footer": {"text": f"{label} · Round {p['rd']}, pick {p['n']} of {len(plan['picks'])}"}}
def card(p):
    pos = {"C": "Centre", "G": "Goalie"}.get(p.get("pos", "")[:1], "Defence" if "efence" in p.get("pos", "").split(" / ")[0] else "Wing")
    return "p/" + "/".join(quote(str(x), safe="") for x in (p["n"], p["player"], p["team"], p["rd"], p.get("num", ""), pos))

def seal():
    plan = (json.load(open(os.environ["GITHUB_EVENT_PATH"])).get("client_payload") or {}).get("plan")
    if not plan: raise SystemExit("No plan in the payload")
    approved = bool(plan.pop("approved", False)); check_plan(plan)
    live = read_live(plan["season"])
    for a, b in zip(live["picks"], plan["picks"]):
        if a["player"] != b["player"]: raise SystemExit("The draft has started and the new plan changes a name already called")
    os.makedirs(os.path.dirname(ENC), exist_ok=True)
    open(ENC, "wb").write(crypt(json.dumps(plan, ensure_ascii=False).encode()))
    json.dump({"season": plan["season"], "start": plan["start"], "gap": plan["gap"], "count": len(plan["picks"]), "approved": approved,
               "sealed_at": now().isoformat(timespec="seconds")}, open(META, "w"), indent=1)
    push([ENC, META], f"Draft: plan sealed, {len(plan['picks'])} picks" + ("" if approved else " (not approved, will not run)"))
    print(f"Sealed {len(plan['picks'])} picks, approved={approved}")

def run():
    git("pull", "-q", "--rebase", ok=True)
    meta = json.load(open(META)) if os.path.exists(META) else {}
    if not meta.get("approved"): print("No approved draft plan; nothing to do"); return
    start = dt.datetime.fromisoformat(meta["start"]); wait = (start - now()).total_seconds()
    if wait > 5.4 * 3600: print("The draft is not today; nothing to do"); return
    if wait < -12 * 3600: print("The draft day has passed; nothing to do"); return
    if read_live(meta["season"])["done"]: print("The draft is finished; nothing to do"); return
    print(f"Waiting for the start at {meta['start']}", flush=True)
    if wait > 120: time.sleep(wait - 120)
    git("pull", "-q", "--rebase", ok=True)                       # last-minute plan changes
    plan = read_plan()
    if not plan: print("The plan is no longer approved; stopping"); return
    start = dt.datetime.fromisoformat(plan["start"]); live = read_live(plan["season"]); total = len(plan["picks"])
    srv = subprocess.Popen([sys.executable, "-m", "http.server", "8765"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); time.sleep(2)
    d = json.load(open("data.json")); last = None
    try:
        with ds.Cards() as cards:
            for p in plan["picks"][len(live["picks"]):]:
                try: png = cards.render(card(p))[0]
                except Exception: png = None; print(f"::warning::Card {p['n']} did not render; posting without it")
                due = start + dt.timedelta(seconds=plan["gap"] * (p["n"] - 1))
                if last: due = max(due, last + dt.timedelta(seconds=plan["gap"]))     # after a restart, keep the gap
                time.sleep(max(0, (due - now()).total_seconds())); last = now()
                for attempt in range(4):
                    try: ds.post(HOOK, "CEHL Draft", message(p, plan, d), png); break
                    except Exception as e:
                        print(f"::warning::Pick {p['n']} attempt {attempt + 1} failed: {type(e).__name__}"); time.sleep(10)
                else: raise SystemExit(f"Pick {p['n']} could not be posted; the next run resumes here")
                live["picks"].append({k: p[k] for k in ("n", "rd", "team", "player")}); live["done"] = p["n"] == total
                json.dump(live, open(LIVE, "w"), ensure_ascii=False, indent=1)
                print(f"{now():%H:%M:%S} pick {p['n']}/{total} posted", flush=True)
                push([LIVE], f"Draft: pick {p['n']} of {total}")
    finally: srv.terminate()

def check():
    plan = json.loads(crypt(open(ENC, "rb").read(), dec=True)); check_plan(plan)
    srv = subprocess.Popen([sys.executable, "-m", "http.server", "8765"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); time.sleep(2)
    d = json.load(open("data.json")); good = 0
    try:
        with ds.Cards() as cards:
            for p in plan["picks"]: message(p, plan, d); good += bool(cards.render(card(p))[0])
    finally: srv.terminate()
    print(f"Plan opens: {len(plan['picks'])} picks, {good} cards rendered, start {plan['start']}, gap {plan['gap']}s, approved={json.load(open(META))['approved']}")
    if good != len(plan["picks"]): raise SystemExit("Some cards did not render")

def preview(fn):
    plan = json.load(open(fn)); check_plan(plan); d = json.load(open("data.json")); os.makedirs("/tmp/draft", exist_ok=True)
    srv = subprocess.Popen([sys.executable, "-m", "http.server", "8765"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); time.sleep(2)
    try:
        with ds.Cards() as cards:
            for p in plan["picks"]:
                open(f"/tmp/draft/{p['n']:02d}.png", "wb").write(cards.render(card(p))[0])
                m = message(p, plan, d); print(m["title"]); print("  " + m["description"].replace("\n", "\n  ")); print("  [" + m["footer"]["text"] + "]")
    finally: srv.terminate()

if __name__ == "__main__":
    {"seal": seal, "run": run, "check": check}.get(sys.argv[1], lambda: preview(sys.argv[2]))()
