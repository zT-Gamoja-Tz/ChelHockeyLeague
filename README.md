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

## 6s tournaments
Separate competition, same players. Key `6S3`, game IDs `6S3-G1`... Everything lives in the five `6s ...` tabs of the season sheet
(6s Setup, 6s Teams, 6s Games, 6s Skaters, 6s Goalies) and goes through the same `scripts/update.sh`.
- `scripts/sixes.py` reads the tabs and builds table, seeded single-game bracket, stats and Team of the Tournament (`sixes` in data.json).
- Draw: `python3 scripts/sixes_fixtures.py 6S3 --games 3 "Team A" "Team B" ...` prints rows for 6s Games. A row with no score is a fixture.
- Shared with 4v4: player profiles and the player rating. 4v4 tables, results, season and all-time totals, leaders and Team of the Week never include 6s games.
- On the site 6s has no page of its own: it sits under the 4s block on Standings, Playoffs, Schedule, Results, Team of the Week and Draft; Home shows each 4s panel with its 6s twin beside it; Stats has a 4s/6s filter. Both formats use the same renderers (tableHTML, brkTree, scTile, lboard), so a layout change applies to both. Links: `#six/table|bracket|fixtures|results|awards|teams|stats`.
- Rating: goals, assists, +/- and goals against are multiplied by "Scoring multiplier" in 6s Setup. `auto` = 4v4 points per skater ÷ 6s points per
  skater, capped at 1. Benchmarks are set on 4v4 games only. The tournament is one rating week (+3 / -5 cap), placed after the "Rated after" season.
- Teams level on points, wins and goal difference: the validator asks for a ruling, recorded in admin.json `sixes.tiebreak` {"6S3": ["Higher seed", "Lower seed"]}.
- Discord: each new 6s score posts to results on push. Queue cards `x/f`, `x/s`, `x/b`, `x/t` for fixtures, table, bracket, Team of the Tournament.
- Sign-up: the 6s form posts to the entry relay (kind `6S`). Until the updated relay is deployed the form gives the GM a copyable entry instead.

## Czech news channel
- Every post to the news channel is repeated in Czech on `DISCORD_WEBHOOK_NEWS_CZECH`, with the same @everyone setting and graphic.
- Queued and scheduled NEWS items need `text_cs` (max 1,990 characters), plus `image_cs` if the graphic has a Czech version. A queued NEWS item without `text_cs` stops the whole queue before anything is sent.
- The weekly spotlight is translated line by line by `scripts/czech.py`. If its wording in `index.html` changes, update the patterns there. A line with no pattern holds back the Czech post only.
- If a Czech post fails, the English one still counts as sent and the workflow run ends red. To send a Czech post alone, queue an item with hook `NEWS_CZECH`.
