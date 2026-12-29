"""Season-sheet reader: columns are found by their heading, never by position.

rows(wb, tab) returns every data row of a tab with its cells in the fixed order listed in SCHEMA, however the
columns are arranged in the sheet. Columns can be moved, inserted or added without touching the website code.
A required heading that has been renamed or deleted stops the build with a message naming it.
"""
import collections

# tab: (heading row, [field, ...]). A field is "Heading" or "Heading|Older name"; "#2" = second column of that
# name; a leading "?" marks a column that may be absent.
SCHEMA = {
    'Results': (4, ['Game ID', 'Season', 'Week', 'Home', 'Home score', 'Away', 'Away score', 'Decision',
                    '?Winner', '?Loser', '?OTL?', 'Stage']),
    'Skaters': (4, ['Game ID', 'Gamertag', 'Pos', 'G', 'A', '+/-', 'HIT', 'BLK', 'TK', 'GV', 'SH', 'PAS%', 'FO%',
                    'Possession|POS#2', 'Team', '?P', '?secs', '?Check', '?Wk', '?Season', '?Stage']),
    'Goalies': (4, ['Game ID', 'Gamertag', 'SV', 'SA', 'GA', '?SV%', 'Team', '?Check', '?Wk', '?Season', '?Stage']),
    'Players': (4, ['Gamertag', 'Team', 'Type', '?Main Pos', '?Joined Wk', '?Trade Block', '?Notes', '?Club GP',
                    'Status', '?Trade Status', '?Played', '?k1', '?k2', '?k3', 'Jersey #']),
    'Fixtures': (4, ['Season', 'Week', 'Home', 'Away', '?Date', '?Time (CET)|Time', '?Code']),
    'Moves': (4, ['Season', 'Week', 'Type', 'Details|Details (who went where)']),
    'Draft Picks': (3, ['Round', 'Original team', 'Owner (if traded)', 'Drafted player', 'Held by', 'Status']),
    'Draft Entries': (1, ['Received', 'Type', 'Gamertag', 'Discord', 'Position', 'Secondary', 'Platform', 'Team',
                          'Availability', 'Season', 'Source', 'Posted to Discord', 'Jersey number', 'Check']),
}


class SheetError(SystemExit):
    pass


def _clean(v): return str(v).strip().lower() if v is not None else ''


def columns(ws, tab):
    """Position of every SCHEMA field in this worksheet (None for an absent optional column)."""
    head_row, fields = SCHEMA[tab]
    seen, at = collections.Counter(), {}
    for i, c in enumerate(ws[head_row]):
        k = _clean(c.value)
        if not k: continue
        seen[k] += 1
        at[k if seen[k] == 1 else f'{k}#{seen[k]}'] = i
    out, missing = [], []
    for f in fields:
        optional, f = f.startswith('?'), f.lstrip('?')
        i = next((at[n.lower()] for n in f.split('|') if n.lower() in at), None)
        if i is None and not optional: missing.append(f.split('|')[0])
        out.append(i)
    if missing:
        raise SheetError(f'ERROR: the "{tab}" tab has no column headed {", ".join(repr(m) for m in missing)} '
                         f'(headings are on row {head_row}). Restore the heading; nothing was published.')
    return out


def rows(wb, tab):
    """Data rows (everything below the heading row), cells in SCHEMA order. Missing tab = no rows."""
    if tab not in wb.sheetnames: return []
    ws = wb[tab]; idx = columns(ws, tab)
    return [tuple(r[i] if i is not None and i < len(r) else None for i in idx)
            for r in ws.iter_rows(min_row=SCHEMA[tab][0] + 1, values_only=True)]


def setup_teams(ws):
    """The Setup tab's team list: the column headed "Teams", wherever it is."""
    for row in ws.iter_rows(min_row=1, max_row=5, values_only=True):
        for i, v in enumerate(row):
            if _clean(v) == 'teams':
                head = list(ws.iter_rows(values_only=True))
                start = head.index(row) + 1
                return [str(r[i]).strip() for r in head[start:] if len(r) > i and r[i] is not None and str(r[i]).strip()]
    raise SheetError('ERROR: the "Setup" tab has no column headed "Teams". Nothing was published.')
