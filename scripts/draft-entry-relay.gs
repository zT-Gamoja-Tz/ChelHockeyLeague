/**
 * CEHL draft entry relay (Google Apps Script web app).
 *
 * The website sign-up form sends entries here. Two entry types:
 *   Player : enters the draft pool (or the free agent list once the draft is done).
 *   GM     : registers a full team: the GM plus up to 6 players, each with a jersey number and position.
 *
 * What it writes:
 *   "Draft Entries" tab (public columns feed the website's draft pool / free agent list)
 *       One row per player. A GM's reserved players are added here as ordinary Player rows,
 *       so the public pool shows every entrant the same way.
 *   "Reserved" tab (PRIVATE, never read by the website or the Hub)
 *       Team, GM, gamertag, CEHL rating at sign-up, and draft order (best first).
 *
 * Every entry needs a jersey number from 1 to 99 (shown on the player's kit on the website).
 *
 * Discord:
 *   Player entries get the usual "has entered the draft" post.
 *   GM entries post that the team has registered (team name and GM only).
 *   Each of the GM's reserved players then gets their own "has entered the draft" post, identical to a
 *   solo entry and with no mention of the team or GM. These are queued and sent one at a time by
 *   postQueued() every QUEUE_EVERY_MIN minutes, so a team's players don't land in the channel together.
 *   Reserved rows already marked "Not posted" for the current season are picked up by the queue as well.
 *
 * Duplicate detection (per season, gamertags compared ignoring case, spaces and symbols):
 *   - a gamertag can only enter once; a player already on a GM's team is told they are already entered,
 *   - a team name can only be registered once,
 *   - a player listed by two GMs is flagged in the Reserved tab's Check column,
 *   - one Discord name used for different gamertags is flagged in the Draft Entries Check column.
 *
 * Spam protection: hidden honeypot field, forms submitted in under 4 seconds are dropped,
 * max 3 entries per Discord name per 6 hours, max 20 entries per 10 minutes overall,
 * and every field is length-limited and stripped of Discord formatting and mentions.
 *
 * 6s tournaments: the 6s form sends kind '6S'. The whole roster (6 to 11 players) goes on the "6s Teams" tab, one row per
 * player. It never touches Draft Entries or the draft pool. Registration is accepted only while the season's Sign-ups cell on
 * "6s Setup" says Open and no 6s game has been drawn for it. Rosters are public (tag, number, position); Discord names are not.
 *
 * Setup (once):
 *   - Open the season sheet > Extensions > Apps Script, paste this file, save.
 *   - Project settings > Script properties > add:
 *       DISCORD_WEBHOOK_ENTRIES = the webhook URL for the draft entries channel
 *       DATA_URL              = https://chelhockeyleague.com/data.json
 *   - Deploy > New deployment > Web app. Execute as: Me. Who has access: Anyone.
 *   - Run installQueueTrigger() once from the editor (approve the permissions) to start the entry queue.
 *   - Send the web app URL to the league admin (it goes in admin.json as entry_url).
 */
const ENTRIES = 'Draft Entries';
const RESERVED = 'Reserved';
const KINDS = ['Player', 'GM'];
const MAX_RESERVED = 6;   // plus the GM = 7
const GITHUB_REPO = 'zT-Gamoja-Tz/ChelHockeyLeague';   // where draft-entry posts are sent from
const QUEUE_EVERY_MIN = 15;   // one queued draft-entry post per run (allowed: 1, 5, 10, 15 or 30)
const E_HEAD = ['Received', 'Type', 'Gamertag', 'Discord', 'Position', 'Secondary', 'Platform', 'Team', 'Availability', 'Season', 'Source', 'Posted to Discord', 'Jersey number', 'Check'];
const R_HEAD = ['Team', 'GM', 'Gamertag', 'Jersey number', 'Position', 'Rating at sign-up', 'Draft order', 'Received', 'Check'];

function doPost(e) {
  try {
    const d = JSON.parse((e && e.postData && e.postData.contents) || '{}');
    // ---- spam protection ----
    if (d.website) return json_({ ok: true });                       // honeypot: hidden field only bots fill in
    if (Number(d.ms) < 4000) return json_({ ok: true });              // form filled in under 4 seconds: a bot
    if (d.kind === '6S') return six_(d);
    const clean = (v, n) => String(v || '').replace(/[`*_~|<>@#\\]/g, '').replace(/\s+/g, ' ').trim().slice(0, n);
    const POS = ['C', 'LW', 'RW', 'LD', 'RD', 'G'];
    const entry = {
      kind: KINDS.indexOf(d.kind) >= 0 ? d.kind : 'Player',
      tag: clean(d.tag, 32), discord: clean(d.discord, 40),
      pos1: POS.indexOf(d.pos1) >= 0 ? d.pos1 : '', pos2: POS.indexOf(d.pos2) >= 0 ? d.pos2 : 'None',
      platform: clean(d.platform, 20), team: clean(d.team, 40), avail: clean(d.avail, 160),
      season: /^S\d{1,2}$/.test(d.season) ? d.season : '', number: Math.round(Number(d.number))
    };
    if (!entry.tag || !entry.discord || !entry.season || entry.tag.length < 3) return json_({ ok: false, error: 'missing' });
    if (!(entry.number >= 1 && entry.number <= 99)) return json_({ ok: false, error: 'number' });
    if (entry.kind === 'GM' && !entry.team) return json_({ ok: false, error: 'missing team' });
    // a gamertag that is clearly an existing player's picks up that player (typed form kept in the Check column)
    const known = names_(data_()), typed = {};
    const resolve = t => { const m = matchTag_(t, known); if (m && m !== t) { typed[norm_(m)] = t; return m; } return t; };
    entry.tag = resolve(entry.tag);

    // GM's team: up to 6 players, each with a jersey number 1-99 and a position; no repeated tags or numbers
    const team = [];
    if (entry.kind === 'GM') {
      const tags = {}, nums = {}; tags[norm_(entry.tag)] = 1; nums[entry.number] = 1;
      for (const r of (Array.isArray(d.reserved) ? d.reserved : []).slice(0, MAX_RESERVED)) {
        const t = clean(r && r.tag, 32), n = Math.round(Number(r && r.number));
        if (!t) continue;
        if (!(n >= 1 && n <= 99)) return json_({ ok: false, error: 'number' });
        if (tags[norm_(t)] || nums[n]) return json_({ ok: false, error: 'repeat' });
        tags[norm_(t)] = 1; nums[n] = 1;
        team.push({ tag: resolve(t), number: n, pos: POS.indexOf(r.pos) >= 0 ? r.pos : '' });
      }
    }

    const cache = CacheService.getScriptCache();
    const burst = Number(cache.get('burst') || 0);
    if (burst >= 20) return json_({ ok: false, error: 'busy' });      // max 20 entries per 10 minutes overall
    const dk = 'd:' + norm_(entry.discord), dn = Number(cache.get(dk) || 0);
    if (dn >= 3) return json_({ ok: false, error: 'limit' });         // max 3 entries per Discord name per 6 hours
    cache.put('burst', String(burst + 1), 600);
    cache.put(dk, String(dn + 1), 21600);

    const lock = LockService.getScriptLock(); lock.waitLock(15000);
    try {
      const ss = SpreadsheetApp.getActiveSpreadsheet();
      const es = sheet_(ss, ENTRIES, E_HEAD);
      const now = new Date();
      // ---- duplicate detection (same season; gamertags compared without case, spaces or symbols) ----
      const have = rowOf_(es, entry.tag, entry.season);
      if (entry.kind === 'Player' && have) return json_({ ok: false, error: 'duplicate' });   // already in, including when reserved by a GM
      if (entry.kind === 'GM') {
        if (have && es.getRange(have, 2).getValue() === 'GM') return json_({ ok: false, error: 'duplicate' });
        if (teamTaken_(es, entry.team, entry.season)) return json_({ ok: false, error: 'team' });
      }
      const vals = [now, entry.kind, entry.tag, entry.discord, entry.pos1, entry.pos2, entry.platform,
                    entry.team, entry.avail, entry.season, entry.kind === 'GM' ? 'GM' : 'Self', '', entry.number];
      let row;
      if (have) { es.getRange(have, 1, 1, vals.length).setValues([vals]); row = have; }       // a signed-up player becoming a GM
      else { es.appendRow(vals); row = es.getLastRow(); }
      if (sameDiscord_(es, entry.discord, entry.tag, entry.season)) es.getRange(row, 14).setValue('Check: Discord name used by another gamertag');
      else if (typed[norm_(entry.tag)]) es.getRange(row, 14).setValue('Matched existing player (entered as ' + typed[norm_(entry.tag)] + ')');

      if (entry.kind === 'GM') {
        team.forEach(p => {
          const r = rowOf_(es, p.tag, entry.season);
          if (r) {                                                      // already signed up themselves: the GM's number is used
            const was = es.getRange(r, 13).getValue();
            if (was !== p.number) { es.getRange(r, 13).setValue(p.number); if (was) es.getRange(r, 14).setValue('Number changed by GM (was ' + was + ')'); }
            return;
          }
          es.appendRow([now, 'Player', p.tag, '', p.pos, 'None', entry.platform, '', '', entry.season, 'Reserved', 'Queued', p.number,
                        typed[norm_(p.tag)] ? 'Matched existing player (entered as ' + typed[norm_(p.tag)] + ')' : '']);
        });
        writeReserved_(ss, entry, team, now);
      }
      CacheService.getScriptCache().remove('feed');
      let posted;
      try { posted = postDiscord_(entry); } catch (err) { posted = { ok: false, why: String(err).slice(0, 120) }; }
      es.getRange(row, 12).setValue(posted.ok ? 'Yes' : 'Failed x1');
      if (!posted.ok) es.getRange(row, 14).setValue('Discord post failed: ' + posted.why);
    } finally { lock.releaseLock(); }
    return json_({ ok: true });
  } catch (err) {
    return json_({ ok: false, error: 'server' });
  }
}

/* ---------- 6s team registration ---------- */
const SIX_TEAMS = '6s Teams', SIX_SETUP = '6s Setup', SIX_GAMES = '6s Games', SIX_MIN = 6, SIX_MAX = 11;   // headings on row 4
function sixRows_(ss, name) {
  const sh = ss.getSheetByName(name);
  return sh && sh.getLastRow() > 4 ? sh.getRange(5, 1, sh.getLastRow() - 4, sh.getLastColumn()).getValues() : [];
}
function six_(d) {
  const clean = (v, n) => String(v || '').replace(/[`*_~|<>@#\\]/g, '').replace(/^[=+]+/, '').replace(/\s+/g, ' ').trim().slice(0, n);
  const POS = ['C', 'LW', 'RW', 'LD', 'RD', 'G'];
  const season = /^6S\d{1,2}$/.test(d.season) ? d.season : '', teamName = clean(d.team, 40), discord = clean(d.discord, 40), platform = clean(d.platform, 20);
  if (!season || !teamName || !discord) return json_({ ok: false, error: 'missing' });
  const known = names_(data_()), tags = {}, nums = {}, players = [];
  for (const r of (Array.isArray(d.players) ? d.players : []).slice(0, SIX_MAX)) {
    const typed = clean(r && r.tag, 32), n = Math.round(Number(r && r.number));
    if (!typed) continue;
    const tag = matchTag_(typed, known) || typed;
    if (!(n >= 1 && n <= 99)) return json_({ ok: false, error: 'number' });
    if (tags[norm_(tag)] || nums[n]) return json_({ ok: false, error: 'repeat' });
    tags[norm_(tag)] = 1; nums[n] = 1;
    players.push({ tag: tag, typed: typed, number: n, pos: POS.indexOf(r.pos) >= 0 ? r.pos : '' });
  }
  if (players.length < SIX_MIN || !players.some(p => p.pos === 'G')) return json_({ ok: false, error: 'missing' });
  const cache = CacheService.getScriptCache(), burst = Number(cache.get('burst') || 0);
  if (burst >= 20) return json_({ ok: false, error: 'busy' });
  const dk = 'd:' + norm_(discord), dn = Number(cache.get(dk) || 0);
  if (dn >= 3) return json_({ ok: false, error: 'limit' });
  cache.put('burst', String(burst + 1), 600); cache.put(dk, String(dn + 1), 21600);

  const lock = LockService.getScriptLock(); lock.waitLock(15000);
  try {
    const ss = SpreadsheetApp.getActiveSpreadsheet(), sh = ss.getSheetByName(SIX_TEAMS);
    const set = sixRows_(ss, SIX_SETUP).find(r => String(r[0]).trim() === season);
    const drawn = sixRows_(ss, SIX_GAMES).some(r => String(r[1]).trim() === season);
    if (!sh || !set || String(set[8]).trim().toLowerCase() !== 'open' || drawn) return json_({ ok: false, error: 'closed' });
    const mine = sixRows_(ss, SIX_TEAMS).filter(r => String(r[1]).trim() === season);
    if (mine.some(r => norm_(r[2]) === norm_(teamName) && String(r[4]).trim())) return json_({ ok: false, error: 'team' });
    const clash = players.find(p => mine.some(r => norm_(r[4]) === norm_(p.tag)));
    if (clash) return json_({ ok: false, error: 'taken', who: clash.typed });
    // a team added by the league before its roster arrived holds one row with no gamertag: the real roster replaces it
    const all = sixRows_(ss, SIX_TEAMS);
    for (let i = all.length - 1; i >= 0; i--)
      if (String(all[i][1]).trim() === season && norm_(all[i][2]) === norm_(teamName) && !String(all[i][4]).trim()) sh.deleteRow(i + 5);
    const now = new Date();
    const rows = players.map((p, i) => [now, season, teamName, i ? 'Player' : 'GM', p.tag, p.number, p.pos, platform, i ? '' : discord, '', '',
      norm_(p.typed) !== norm_(p.tag) ? 'Matched existing player (entered as ' + p.typed + ')' : '']);
    const at = Math.max(5, sh.getLastRow() + 1);
    sh.getRange(at, 1, rows.length, rows[0].length).setValues(rows);
    cache.remove('feed');
    let posted;
    try {
      posted = send_({ title: ('🏒 ' + teamName + ' have entered ' + (String(set[1]).trim() || '6s')).slice(0, 256),
        description: players.map((p, i) => '**' + (p.pos || '-') + '** ' + p.tag + ' #' + p.number + (i ? '' : ' · GM')).join('\n') + '\n\nchelhockeyleague.com/#six/teams',
        color: 0xFF2D6F, footer: { text: '6s team registration' } });
    } catch (err) { posted = { ok: false, why: String(err).slice(0, 120) }; }
    sh.getRange(at, 11).setValue(posted.ok ? 'Yes' : 'Failed: ' + posted.why);
  } finally { lock.releaseLock(); }
  return json_({ ok: true });
}
/** Public 6s rosters for the website: no Discord names. */
function sixFeed_() {
  const t = {}, out = [];
  sixRows_(SpreadsheetApp.getActiveSpreadsheet(), SIX_TEAMS).forEach(r => {
    const s = String(r[1]).trim(), team = String(r[2]).trim(), tag = String(r[4]).trim(); if (!s || !team) return;
    const k = s + '|' + norm_(team); if (!t[k]) { t[k] = { season: s, team: team, gm: '', players: [] }; out.push(t[k]); }
    if (!tag) return;
    const gm = String(r[3]).trim().toUpperCase() === 'GM'; if (gm) t[k].gm = tag;
    t[k].players.push({ tag: tag, number: Number(r[5]) || null, pos: String(r[6]).trim(), gm: gm });
  });
  return out;
}

/** Time-driven: posts the next queued draft entry (a GM's reserved player) as a normal "has entered the draft" post.
 *  One post per run, current season only, in sheet order. Rows go Queued / Not posted -> Yes (or Failed, not retried). */
function postQueued() {
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(10000)) return;
  try {
    const es = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(ENTRIES);
    if (!es || es.getLastRow() < 2) return;
    const v = es.getRange(2, 1, es.getLastRow() - 1, 14).getValues();
    const num = s => Number(String(s).replace(/^S/, '')) || 0;
    const cur = v.reduce((m, r) => num(r[9]) > num(m) ? r[9] : m, '');
    const tries = st => st === 'Queued' || st === 'Not posted' ? 0 : (/^Failed( x(\d))?/.exec(st) ? Number((/x(\d)/.exec(st) || [0, 1])[1]) : 9);
    for (let i = 0; i < v.length; i++) {
      const r = v[i], st = String(r[11] || '');
      if (r[1] !== 'Player' || r[10] !== 'Reserved' || r[9] !== cur || tries(st) >= 3) continue;
      let res;
      try {
        res = postDiscord_({ kind: 'Player', tag: String(r[2]), discord: String(r[3] || ''), pos1: r[4], pos2: r[5] || 'None',
                             platform: r[6], avail: String(r[8] || ''), season: r[9], number: r[12] });
      } catch (err) { res = { ok: false, why: String(err).slice(0, 120) }; }
      if (res.ok) { es.getRange(i + 2, 12).setValue('Yes'); if (/^Discord post failed/.test(r[13])) es.getRange(i + 2, 14).setValue(''); }
      else {
        const n = tries(st) + 1;
        es.getRange(i + 2, 12).setValue(n >= 3 ? 'Failed x3' : 'Failed x' + n);
        es.getRange(i + 2, 14).setValue('Discord post failed: ' + res.why);
      }
      return;                                   // one post per run
    }
  } finally { lock.releaseLock(); }
}

/** Run once from the editor: (re)creates the timer that drains the entry queue. */
function queueStatus() {   // run from the editor to see whether the timer exists and what is waiting
  const t = ScriptApp.getProjectTriggers().filter(x => x.getHandlerFunction() === 'postQueued').length;
  const es = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(ENTRIES);
  const left = es ? es.getRange(2, 12, Math.max(1, es.getLastRow() - 1), 1).getValues().filter(r => /Queued|Not posted|Failed x[12]$/.test(r[0])).length : 0;
  Logger.log('Queue timers: ' + t + ' · posts waiting: ' + left);
}
function installQueueTrigger() {
  ScriptApp.getProjectTriggers().filter(t => t.getHandlerFunction() === 'postQueued').forEach(t => ScriptApp.deleteTrigger(t));
  ScriptApp.newTrigger('postQueued').timeBased().everyMinutes(QUEUE_EVERY_MIN).create();
}

/** GET ?feed=public : the public sign-up list for the website (live draft pool and registered teams).
 *  Only public columns: type, gamertag, positions, platform, season, and the team name on GM rows.
 *  Discord names, availability and the private Reserved tab are never sent. Cached for 60 seconds. */
function doGet(e) {
  if (!(e && e.parameter && e.parameter.feed === 'public')) return json_({ ok: true, service: 'CEHL entry relay' });
  const cache = CacheService.getScriptCache(), hit = cache.get('feed');
  if (hit) return ContentService.createTextOutput(hit).setMimeType(ContentService.MimeType.JSON);
  const es = SpreadsheetApp.getActiveSpreadsheet().getSheetByName(ENTRIES), out = [], known = names_(data_());
  if (es && es.getLastRow() > 1) {
    es.getRange(2, 1, es.getLastRow() - 1, 10).getValues().forEach(r => {
      if (!r[2] || KINDS.indexOf(r[1]) < 0) return;
      out.push({ kind: r[1], tag: matchTag_(String(r[2]).trim(), known) || String(r[2]).trim(), pos1: String(r[4] || ''), pos2: String(r[5] || ''), platform: String(r[6] || ''),
                 team: r[1] === 'GM' ? String(r[7] || '').trim() : '', season: String(r[9] || '').trim() });
    });
  }
  const body = JSON.stringify({ ok: true, entries: out, six: sixFeed_(), at: new Date().toISOString() });
  cache.put('feed', body, 60);
  return ContentService.createTextOutput(body).setMimeType(ContentService.MimeType.JSON);
}

function sheet_(ss, name, head) {
  const sh = ss.getSheetByName(name) || ss.insertSheet(name);
  if (sh.getLastRow() === 0) { sh.appendRow(head); sh.setFrozenRows(1); }
  return sh;
}

function norm_(s) { return String(s || '').toLowerCase().replace(/[^a-z0-9]/g, ''); }

/* ---- gamertag matching (same rules as scripts/tagmatch.py) ----
 * A typed gamertag picks up an existing league player when it is clearly the same person:
 * same name with only digits added/dropped at the end (both 5+ letters), one letter off (both 7+),
 * or two letters off (both 10+). Only a single clear candidate counts. */
function lev_(a, b) {
  if (Math.abs(a.length - b.length) > 3) return 4;
  let prev = []; for (let j = 0; j <= b.length; j++) prev[j] = j;
  for (let i = 1; i <= a.length; i++) {
    const cur = [i];
    for (let j = 1; j <= b.length; j++) cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (a[i - 1] !== b[j - 1] ? 1 : 0));
    prev = cur;
  }
  return prev[b.length];
}
function closeTag_(a, b) {
  if (a === b) return true;
  const s = a.length <= b.length ? a : b, l = a.length <= b.length ? b : a;
  if (s.length >= 5 && l.indexOf(s) === 0 && /^\d+$/.test(l.slice(s.length))) return true;
  const d = lev_(a, b), m = Math.min(a.length, b.length);
  return (m >= 7 && d <= 1) || (m >= 10 && d <= 2);
}
function matchTag_(tag, names) {
  const n = norm_(tag); if (!n) return null;
  const ex = names.find(x => norm_(x) === n); if (ex) return ex;
  const c = names.filter(x => closeTag_(n, norm_(x)));
  return c.length === 1 ? c[0] : null;
}

/** League data (data.json) and its player names. */
function data_() {
  try {
    const src = PropertiesService.getScriptProperties().getProperty('DATA_URL');
    return src ? JSON.parse(UrlFetchApp.fetch(src, { muteHttpExceptions: true }).getContentText()) : {};
  } catch (e) { return {}; }
}
function names_(d) { return ((d && d.players) || []).map(p => p.name); }


function rowOf_(sh, tag, season) {
  const n = sh.getLastRow() - 1;
  if (n < 1) return 0;
  const t = norm_(tag), v = sh.getRange(2, 1, n, 10).getValues();
  for (let i = 0; i < v.length; i++) if (norm_(v[i][2]) === t && v[i][9] === season) return i + 2;
  return 0;
}

function teamTaken_(sh, team, season) {
  const n = sh.getLastRow() - 1;
  if (n < 1) return false;
  const t = norm_(team);
  return sh.getRange(2, 1, n, 10).getValues().some(r => r[1] === 'GM' && r[9] === season && norm_(r[7]) === t);
}

function sameDiscord_(sh, discord, tag, season) {
  const n = sh.getLastRow() - 1;
  if (n < 1) return false;
  const dd = norm_(discord), t = norm_(tag);
  return sh.getRange(2, 1, n, 10).getValues().some(r => r[9] === season && norm_(r[3]) === dd && norm_(r[2]) !== t);
}

/** Private list of the GM's 7, in draft order: rated players best first, then new players in the order the GM listed them.
 *  Flags a player reserved by more than one team. */
function writeReserved_(ss, entry, team, now) {
  const rs = sheet_(ss, RESERVED, R_HEAD);
  const key = norm_(entry.team);
  if (rs.getLastRow() > 1) {                                        // a GM re-registering replaces their old list
    const v = rs.getRange(2, 1, rs.getLastRow() - 1, 1).getValues();
    for (let i = v.length - 1; i >= 0; i--) if (norm_(v[i][0]) === key) rs.deleteRow(i + 2);
  }
  const others = {};
  if (rs.getLastRow() > 1) rs.getRange(2, 1, rs.getLastRow() - 1, 3).getValues().forEach(r => { others[norm_(r[2])] = r[0]; });
  const rating = ratings_();
  const seven = [{ tag: entry.tag, number: entry.number, pos: entry.pos1 }].concat(team)
    .map((p, i) => Object.assign({ i: i, r: rating[norm_(p.tag)] }, p));
  seven.sort((a, b) => (a.r == null) - (b.r == null) || (b.r || 0) - (a.r || 0) || a.i - b.i);
  seven.forEach((x, n) => rs.appendRow([entry.team, entry.tag, x.tag, x.number, x.pos, x.r == null ? 'New' : x.r, n + 1, now,
    others[norm_(x.tag)] ? 'Also reserved by ' + others[norm_(x.tag)] : '']));
}

function ratings_() {
  try {
    const src = PropertiesService.getScriptProperties().getProperty('DATA_URL');
    if (!src) return {};
    const d = JSON.parse(UrlFetchApp.fetch(src, { muteHttpExceptions: true }).getContentText());
    const out = {};
    (d.players || []).forEach(p => { if (p.rating != null) out[norm_(p.name)] = p.rating; });
    return out;
  } catch (e) { return {}; }
}

function postDiscord_(entry) {
  const url = PropertiesService.getScriptProperties().getProperty('DISCORD_WEBHOOK_ENTRIES');
  if (!url && !PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN')) return { ok: false, why: 'no webhook or GitHub token set' };
  const season = entry.season ? 'Season ' + entry.season.replace(/^S/, '') : 'the';
  let embed;
  if (entry.kind === 'GM') {
    embed = {
      title: ('🏒 ' + entry.team + ' have registered for the ' + season + ' draft').slice(0, 256),
      description: '**GM:** ' + entry.tag + ' · **Platform:** ' + entry.platform,
      color: 0x89040C, footer: { text: 'Team registration' }
    };
  } else {
    const lines = [
      '**Position:** ' + entry.pos1 + (entry.pos2 && entry.pos2 !== 'None' ? ' / ' + entry.pos2 : ''),
      '**Platform:** ' + entry.platform + ' · **Number:** #' + entry.number + (entry.discord ? ' · **Discord:** ' + entry.discord : ''),
      entry.avail ? '**Availability:** ' + entry.avail : ''
    ].filter(String);
    const hist = history_(entry.tag);
    embed = {
      title: ('📝 ' + entry.tag + ' has entered the ' + season + ' draft').slice(0, 256),
      description: (lines.join('\n') + '\n\n' + hist.join('\n')).slice(0, 3800),
      color: 0xFB3449, footer: { text: 'Draft pool' }
    };
  }
  return send_(embed);
}

/** Sends one embed to #draft-entries. */
function send_(embed) {
  const url = PropertiesService.getScriptProperties().getProperty('DISCORD_WEBHOOK_ENTRIES');
  // Preferred route: hand the post to GitHub, which posts it to #draft-entries (Discord often blocks Google's shared servers).
  const gh = PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN');
  if (gh) {
    const r = UrlFetchApp.fetch('https://api.github.com/repos/' + GITHUB_REPO + '/dispatches', {
      method: 'post', contentType: 'application/json', muteHttpExceptions: true,
      headers: { Authorization: 'Bearer ' + gh, Accept: 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28' },
      payload: JSON.stringify({ event_type: 'cehl-entry', client_payload: { embed: embed } })
    });
    const c = r.getResponseCode();
    return { ok: c === 204, via: 'GitHub', why: 'GitHub HTTP ' + c + ' ' + String(r.getContentText() || '').slice(0, 100) };
  }
  if (!url) return { ok: false, why: 'no webhook or GitHub token set' };
  const send = () => UrlFetchApp.fetch(url, {
    method: 'post', contentType: 'application/json', muteHttpExceptions: true,
    payload: JSON.stringify({ username: 'CEHL Entries', embeds: [embed], allowed_mentions: { parse: [] } })
  });
  let res = send();
  if (res.getResponseCode() === 429) {                       // Discord rate limit: wait as told, then try once more
    let wait = 2;
    try { wait = Number(JSON.parse(res.getContentText()).retry_after) || 2; } catch (e) {}
    Utilities.sleep(Math.min(30, wait + 0.5) * 1000);
    res = send();
  }
  const code = res.getResponseCode();
  return { ok: code < 300, why: 'HTTP ' + code + ' ' + String(res.getContentText() || '').slice(0, 100) };
}

function history_(tag) {
  try {
    const src = PropertiesService.getScriptProperties().getProperty('DATA_URL');
    if (!src) return [];
    const d = JSON.parse(UrlFetchApp.fetch(src, { muteHttpExceptions: true }).getContentText());
    const m = matchTag_(tag, names_(d)), p = m ? (d.players || []).find(x => x.name === m) : null;
    if (!p) return ['_New to the CEHL. No previous league games._'];
    const out = ['**CEHL history**'];
    Object.keys(p.seasons || {}).sort().forEach(s => {
      const v = p.seasons[s], sk = v.sk || {}, gk = v.gk || {}, bits = [];
      if (sk.gp) bits.push(sk.gp + ' GP · ' + (sk.g | 0) + 'G ' + (sk.a | 0) + 'A ' + (sk.p | 0) + 'P');
      if (gk.gp) bits.push(gk.gp + ' GP in goal' + (gk.svp != null ? ' · ' + gk.svp.toFixed(3).replace(/^0/, '') + ' SV%' : ''));
      if (bits.length) out.push('Season ' + s.slice(1) + ' · ' + (v.team || 'Free agent') + ' · ' + bits.join(' · '));
    });
    if (p.rating != null) out.push('Rating **' + p.rating + '** · ' + (p.pos || ''));
    const t = (p.trophies || []).map(x => x.label);
    if (t.length) {
      const c = {}; t.forEach(l => c[l] = (c[l] || 0) + 1);
      out.push('🏆 ' + Object.keys(c).map(k => c[k] > 1 ? k + ' ×' + c[k] : k).join(', '));
    }
    return out;
  } catch (e) { return []; }
}

function json_(o) { return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON); }
