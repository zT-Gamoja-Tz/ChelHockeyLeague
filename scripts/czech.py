"""Czech version of the auto-written league spotlight (the weekly news post).

The spotlight text is built from fixed sentence patterns in index.html (card "n"), so each line is translated by
pattern. A line that matches nothing raises Untranslated: the Czech post is then held back rather than sent half in
English. If the wording in index.html changes, add or change the pattern here.
Phrasing avoids past-tense verbs on names, because Czech verbs would need each club's or player's gender.
"""
import re

class Untranslated(Exception): pass

def plural(n, one, few, many):
    n = int(n); return f"{n} {one if n == 1 else few if 2 <= n <= 4 else many}"

STAGES = {"Winners final": "finále vítězné větve", "5th place final": "finále o 5. místo"}
def stage(s):
    s = s.strip()
    if s in STAGES: return STAGES[s]
    m = re.fullmatch(r"(Winners|Losers) semi-final (\d)", s)
    if m: return f"{m[2]}. semifinále {'vítězné větve' if m[1] == 'Winners' else 'větve poražených'}"
    raise Untranslated(s)
STAGE_RE = r"(?:Winners|Losers) semi-final \d|Winners final|5th place final"

def label(s):
    m = re.fullmatch(r"Playoffs · week (\d+)", s)
    if m: return f"Play-off · {m[1]}. týden"
    m = re.fullmatch(r"Match week (\d+)", s)
    if m: return f"{m[1]}. zápasový týden"
    raise Untranslated(s)

def stats(line):
    out = []
    for seg in line.split(" · "):
        pre = ""
        if seg.startswith("season "): pre, seg = "sezóna ", seg[7:]
        for pat, f in ((r"(\d+) GP", lambda m: plural(m[1], "zápas", "zápasy", "zápasů")),
                       (r"avg game rating ([\d.]+)", lambda m: "průměrné hodnocení zápasu " + m[1].replace(".", ",")),
                       (r"rating (\d+)( \([+-]\d+\))?", lambda m: f"hodnocení {m[1]}{m[2] or ''}"),
                       (r"(\d+)G (\d+)A in (\d+) games?", lambda m: f"{m[1]} G + {m[2]} A, {plural(m[3], 'zápas', 'zápasy', 'zápasů')}"),
                       (r"(\d+)G (\d+)A (\d+)P in (\d+) GP", lambda m: f"{m[1]} G + {m[2]} A = {plural(m[3], 'bod', 'body', 'bodů')}, {plural(m[4], 'zápas', 'zápasy', 'zápasů')}"),
                       (r"([\d.]+) SV%", lambda m: f"úspěšnost zákroků {m[1]}")):
            m = re.fullmatch(pat, seg)
            if m: out.append(pre + f(m)); break
        else: raise Untranslated(line)
    return " · ".join(out)

def pulse(line):
    out, rest = [], line.strip()
    while rest:
        for pat, f in (
            (rf"(.+?) took ({STAGE_RE}) \((\d+–\d+)\)\.", lambda m: f"{stage(m[2])[0].upper()}{stage(m[2])[1:]}: postupuje {m[1]} ({m[3]})."
                 if "semi" in m[2] else f"{stage(m[2])[0].upper()}{stage(m[2])[1:]}: vítěz {m[1]} ({m[3]})."),
            (r"The bracket is complete\.", lambda m: "Play-off je kompletně odehrané."),
            (rf"Still to play: (.+ v .+ \((?:{STAGE_RE})\))\.", lambda m: "Zbývá odehrát: " + re.sub(rf"\(({STAGE_RE})\)", lambda k: f"({stage(k[1])})", m[1]) + "."),
            (r"Top three: (.+?) pts\.(?= Form team:|$)", lambda m: f"První tři: {m[1]} b."),
            (r"Form team: (.+) went (\d+)–(\d+)\.", lambda m: f"Tým ve formě: {m[1]} (výhry {m[2]}, prohry {m[3]})."),
        ):
            m = re.match(pat, rest)
            if m: out.append(f(m)); rest = rest[m.end():].strip(); break
        else: raise Untranslated(line)
    return " ".join(out)

FIXED = {"": "", "**Results**": "**Výsledky**", "**Key moments**": "**Klíčové momenty**", "**Rating movers**": "**Změny hodnocení**",
         "**League pulse**": "**Tep ligy**", "**Up next**": "**Co nás čeká**", "A quiet week on the ice.": "Klidný týden na ledě.",
         "Full stats: <https://chelhockeyleague.com>": "Kompletní statistiky: <https://chelhockeyleague.com>"}
LINES = (
    (r"📰 \*\*LEAGUE SPOTLIGHT \| Season (\d+) · (.+)\*\*", lambda m: f"📰 **LIGA POD LUPOU | Sezóna {m[1]} · {label(m[2])}**"),
    (r"(?:Another playoff week|\*\*(Match week \d+)\*\*) is in the books\. (\d+) games?, (\d+) goals\.",
     lambda m: (f"**{label(m[1])}** je za námi. " if m[1] else "Další týden play-off je za námi. ") + f"{plural(m[2], 'zápas', 'zápasy', 'zápasů')}, {plural(m[3], 'gól', 'góly', 'gólů')}."),
    (r"⭐ \*\*Player of the week: (.+)\*\* \((.+)\)", lambda m: f"⭐ **Hráč týdne: {m[1]}** ({m[2]})"),
    (r"(📈|📉) (.+) ([+-]\d+) → (\d+)", lambda m: m[0]),
    (r"• (.+ \d+–\d+ .+?)(?: \((OT|SO)\))?", lambda m: f"• {m[1]}" + ({"OT": " (po prodloužení)", "SO": " (po nájezdech)"}[m[2]] if m[2] else "")),
    (r"…and (\d+) more on the site", lambda m: f"…a další na webu ({m[1]})"),
    (rf"• (.+) vs (.+?)(?: · ({STAGE_RE}))?", lambda m: f"• {m[1]} vs {m[2]}" + (f" · {stage(m[3])}" if m[3] else "")),
    (r"🏅 (.+) reaches (\d+) career points", lambda m: f"🏅 {m[1]}: {m[2]} bodů v kariéře"),
    (r"🎯 (.+) hits (\d+) career goals", lambda m: f"🎯 {m[1]}: {m[2]} gólů v kariéře"),
    (r"📜 League record: (.+) puts up (\d+) points in one game \((\d+)G (\d+)A.*\)", lambda m: f"📜 Rekord ligy: {m[1]}, {plural(m[2], 'bod', 'body', 'bodů')} v jednom zápase ({m[3]} G + {m[4]} A)"),
    (r"⚡ Upset: (.+) \((\d+)\) beat (.+) \((\d+)\) (\d+–\d+)", lambda m: f"⚡ Překvapení: {m[1]} ({m[2]}.) – {m[3]} ({m[4]}.) {m[5]}"),
    (r"🔥 Statement win: (.+)", lambda m: f"🔥 Jasná výhra: {m[1]}"),
)
def spotlight(text):
    out, prev, src = [], "", text.split("\n")
    for ln in src:
        if ln in FIXED: out.append(FIXED[ln])
        elif prev.startswith("⭐"): out.append(stats(ln))
        elif prev == "**League pulse**": out.append(pulse(ln))
        else:
            for pat, f in LINES:
                m = re.fullmatch(pat, ln)
                if m: out.append(f(m)); break
            else: raise Untranslated(ln)
        prev = ln
    return "\n".join(out)
