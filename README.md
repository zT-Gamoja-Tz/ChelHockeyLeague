# chelhockeyleague.com

Static site (GitHub Pages). `index.html` renders `data.json`; nothing else is hand-edited.

## Updating the site
1. Enter results / roster changes in the season Google Sheet (CHL_S{n}).
2. Export the sheet as .xlsx and run `scripts/update.sh <file.xlsx>`.
   - `scripts/build_data.py` builds the data (standings, playoffs, ratings, stats, draft pool, profiles).
   - `scripts/validate.py` re-reads the sheet and checks every result, stat row, standing, bracket series,
     rating week, profile team/jersey and the draft pool against the build. Any ERROR stops the update.
   - `scripts/smoke_test.py` renders every page (desktop + mobile), opens every player card and team page,
     and checks home, results, bracket, power ranking, stats and draft pool show the new data.
   - Only when all three pass is `data.json` replaced. Then commit and push.
3. Manual rulings (void games, week fixes, buffs/nerfs, champions, display names) live in `data/admin.json`.

## Where data comes from
- Team and jersey number on a profile: Players tab (`Team`, `Jersey #`). A blank Jersey # falls back to the
  number given on the player's latest sign-up.
- Draft pool and registered teams: Draft Entries tab, and live from the entry relay (`scripts/draft-entry-relay.gs`,
  `?feed=public`), so new sign-ups appear on the site within a minute without a rebuild.
- Registered teams join the standings of their season automatically (pre-season table until games are played).
