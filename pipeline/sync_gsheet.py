"""
sync_gsheet.py
==============
Sync the wish / warp history of both games to one Google Sheet:

    Genshin Impact    data/data_clean_gi.csv   (preprocess.py --game gi)
    Honkai: Star Rail data/data_clean_hsr.csv  (preprocess.py --game hsr)

Layout
------
One tab per account, named with the game prefix:
    GI - <uid>        (e.g. "GI - 887284572")      see --gi-tab-name
    HSR - <account>   (e.g. "HSR - Default")
Each tab holds one table per banner, side by side, with the columns
No. | Date | Name | Rarity | Pity | Result.
    GI : Character Event | Weapon Event | Standard | Beginners
    HSR: Character Event | Light Cone Event | Collab Character Event |
         Collab Light Cone Event | Standard | Beginners
  - By default only 4* and 5* pulls are listed (--include-3star adds 3*).
  - Newest pull first. "No." is the pull's position inside its banner.
  - Above each table: pulls, 5*/4* counts and the current 5*/4* pity.
  - Result = Win / Lose / Guaranteed (50-50 outcome; "-" on Standard/Beginners).
Banners, hard pity and colours come from config.py.

Look
----
  - Tab colour per game, one font for the whole tab, a coloured rule under the title.
  - Banner header + summary are merged across the table and tinted with the banner colour.
  - 5* rows are gold, 4* rows are lavender, other rows are banded; rarity text is coloured.
  - 5* pity is green when early (<= 40% of hard pity) and red when late (>= 80%).
  - Win / Lose / Guaranteed are colour badges; each table has a light outline.

Safety (existing data is never deleted)
---------------------------------------
  - Tabs of accounts that are no longer in the CSV are left untouched.
  - A tab is only rewritten if the new total pull count is >= the count
    already in the sheet (cell D2). A smaller export (e.g. a fresh browser
    with partial history) is skipped with a warning; use --force to override.
  - Old GI tabs from before the prefix change (named after the account) are
    renamed to the new "GI - ..." name, not duplicated. The same happens when
    GACHA_MASK_UID is switched on or off ("GI - 887284572" <-> "GI - 88xxxxx72").
  - A tab is never cleared in place: the new content is written to a temporary
    tab ("~new <title>") first and swapped in only when that succeeded. If the
    write fails (quota, network) the existing tab stays exactly as it was.

Usage
-----
    pip install pandas gspread
    python -m pipeline sync                           # CSV -> Google Sheet (both games)
    python pipeline/sync_gsheet.py --preprocess       # raw data -> CSV -> Google Sheet
    python pipeline/sync_gsheet.py --games hsr        # only one game (gi / hsr)
    python pipeline/sync_gsheet.py --dry-run          # no Google access, just a preview

Settings, in order of priority (flag > environment > file):
    credentials/secret.toml   [gsheet] spreadsheet_id  +  [gcp_service_account] (default)
    --sheet-id / GSHEET_ID                       id of the Google Sheet
    --creds    / GOOGLE_APPLICATION_CREDENTIALS  service-account key as a JSON file
    GCP_SERVICE_ACCOUNT_JSON                     the key's JSON text itself (used by CI)

Keep the service-account key out of version control (add `credentials/`
to .gitignore) and never share it: anyone with it can edit the sheet.
"""

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

if __package__:
    from .config import CREDENTIALS_DIR, GAMES, GameConfig, default_clean_csv
    from .utils import get_logger, same_uid
else:
    from config import CREDENTIALS_DIR, GAMES, GameConfig, default_clean_csv
    from utils import get_logger, same_uid

log = get_logger("sync")

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # older Python: pip install tomli
    tomllib = None

# ----------------------------------------------------------------------------
# Constants
# ----------------------------------------------------------------------------
DEFAULT_CSV = {"GI": default_clean_csv("GI"), "HSR": default_clean_csv("HSR")}
DEFAULT_SECRETS = CREDENTIALS_DIR / "secret.toml"
DEFAULT_CREDS = CREDENTIALS_DIR / "service_account.json"

COLUMNS = ["No.", "Date", "Name", "Rarity", "Pity", "Result"]
COL_WIDTHS = [55, 130, 210, 65, 55, 105]  # pixels, per table column
TABLE_WIDTH = len(COLUMNS)
GAP = 1
COL_NO, COL_DATE, COL_NAME, COL_RARITY, COL_PITY, COL_RESULT = range(TABLE_WIDTH)

# 0-based row indexes inside a tab (row 2 is a thin spacer)
ROW_TITLE, ROW_META, ROW_BANNER, ROW_SUMMARY, ROW_HEADER = 0, 1, 3, 4, 5
ROW_DATA = 6
TOTAL_CELL = "D2"  # holds the account's total pulls (used by the safety check)

# row heights in pixels
HEIGHTS = {ROW_TITLE: 46, ROW_META: 26, 2: 8, ROW_BANNER: 32, ROW_SUMMARY: 40, ROW_HEADER: 30}
DATA_ROW_HEIGHT = 24
GAP_WIDTH = 24

# look
FONT, FONT_SIZE = "Roboto", 10
INK, NAVY, GREY, LINE = "#222233", "#1e1e42", "#6b6b86", "#e3e3e8"
BAND = "#f7f7fa"
GAME_ACCENT = {"GI": "#d4a017", "HSR": "#6c5ce7"}  # tab colour + rule under the title
RESULT_STYLE = (  # text, background, foreground
    ("Win", "#cfeccf", "#1b6b2b"),
    ("Lose", "#f7d0d3", "#a3212e"),
    ("Guaranteed", "#c9ece6", "#1c6b61"),
)
STAR5_BG, STAR4_BG = "#fff3d6", "#f4f0ff"
STAR_TEXT = (("5★", "#a8740a"), ("4★", "#6c3fc4"), ("3★", GREY))
PITY_LATE_AT, PITY_EARLY_AT = 0.8, 0.4  # share of hard pity
PITY_LATE_FG, PITY_EARLY_FG = "#a3212e", "#1b6b2b"
TOTAL_NUMBER_FORMAT = {"type": "NUMBER", "pattern": "#,##0"}

TMP_PREFIX, OLD_PREFIX = "~new ", "~old "


def n_cols(cfg: GameConfig) -> int:
    n = len(cfg.sheet_banners)
    return n * TABLE_WIDTH + (n - 1) * GAP


def table_start(t: int) -> int:
    """First column (0-based) of the t-th banner table."""
    return t * (TABLE_WIDTH + GAP)


# ----------------------------------------------------------------------------
# Data shaping (pure functions, no Google access)
# ----------------------------------------------------------------------------
def load_clean(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path)
    df["datetime"] = pd.to_datetime(df["datetime"], errors="coerce")
    df = df[df["datetime"].notna()].copy()
    for col in ("uid", "win_50_50"):
        if col not in df.columns:
            df[col] = np.nan
    sort_cols = ["datetime", "pull_number"] if "pull_number" in df.columns else ["datetime"]
    return df.sort_values(sort_cols, kind="mergesort").reset_index(drop=True)


def account_order(df: pd.DataFrame) -> list:
    """Main account first (name contains 'main', else most pulls), rest A-Z."""
    counts = df["account"].value_counts()
    mains = [a for a in counts.index if "main" in str(a).lower()]
    main = mains[0] if mains else counts.idxmax()
    return [main] + sorted(a for a in df["account"].unique() if a != main)


def current_pity(banner_df: pd.DataFrame, star: int):
    """Pulls since the last pull of this rarity (4* and 5* counters are independent)."""
    if banner_df.empty:
        return None
    pos = np.flatnonzero((banner_df["rarity"] == star).to_numpy())
    return len(banner_df) if len(pos) == 0 else len(banner_df) - int(pos[-1]) - 1


def _num(x):
    return "" if pd.isna(x) else int(x)


def uid_of(acc_df: pd.DataFrame):
    return acc_df["uid"].dropna().iloc[0] if acc_df["uid"].notna().any() else ""


def banner_table(cfg: GameConfig, acc_df: pd.DataFrame, banner: str, include_3star: bool):
    """Return (summary_text, data_rows) for one banner of one account."""
    b = acc_df[acc_df["banner_type"] == banner].reset_index(drop=True)
    b["no"] = np.arange(1, len(b) + 1)
    hard5 = cfg.hard_pity.get(banner, cfg.default_hard_pity)
    hard4 = cfg.hard_pity_4
    limit = (getattr(cfg, "pull_limit", None) or {}).get(banner)   # Beginners: pull limit, not a pity

    p5, p4 = current_pity(b, 5), current_pity(b, 4)
    summary = (
        f"Pulls {len(b):,} · 5★ {int((b['rarity'] == 5).sum())} · 4★ {int((b['rarity'] == 4).sum())}"
        f" · Pity 5★ {p5 if p5 is not None else '-'}/{hard5} · 4★ {p4 if p4 is not None else '-'}/{hard4}"
        + (f" · limit {limit} pulls" if limit else "")
    )

    shown = b if include_3star else b[b["rarity"] >= 4]
    rows = []
    for r in shown.sort_values("no", ascending=False).itertuples(index=False):
        rarity = "" if pd.isna(r.rarity) else f"{int(r.rarity)}★"
        result = r.win_50_50 if isinstance(r.win_50_50, str) and r.win_50_50 else "-"
        rows.append([int(r.no), r.datetime.strftime("%Y-%m-%d %H:%M"), str(r.item_name), rarity, _num(r.pity), result])
    return summary, rows


def build_account_grid(cfg: GameConfig, acc_df: pd.DataFrame, label: str, synced_at: str, include_3star: bool = False):
    """Return (grid, table_row_counts). grid is a list of equal-length rows."""
    tables = [banner_table(cfg, acc_df, name, include_3star) for name in cfg.sheet_banners]
    n_data = max((len(rows) for _, rows in tables), default=0)
    grid = [[""] * n_cols(cfg) for _ in range(ROW_DATA + n_data)]

    uid = uid_of(acc_df)
    grid[ROW_TITLE][0] = f"👤 {cfg.sheet_prefix} · {label}"
    if cfg.key == "GI":
        meta_label, meta_value = "UID", str(uid)
    else:  # StarRailStation backups carry no game UID; show the profile key instead
        key = acc_df["profile_key"].dropna().iloc[0] if "profile_key" in acc_df and acc_df["profile_key"].notna().any() else ""
        meta_label, meta_value = "Profile", str(int(key)) if key != "" else ""
    grid[ROW_META][0:6] = [meta_label, meta_value, "Total pulls", len(acc_df), "Last sync", synced_at]

    for t, (name, (summary, rows)) in enumerate(zip(cfg.sheet_banners, tables)):
        icon = cfg.sheet_banner_style.get(name, ("", ""))[0]
        c0 = table_start(t)
        grid[ROW_BANNER][c0] = f"{icon} {name}".strip()
        grid[ROW_SUMMARY][c0] = summary
        grid[ROW_HEADER][c0:c0 + TABLE_WIDTH] = COLUMNS
        for i, row in enumerate(rows):
            grid[ROW_DATA + i][c0:c0 + TABLE_WIDTH] = row
    return grid, [len(rows) for _, rows in tables]


# ----------------------------------------------------------------------------
# Formatting requests (Sheets API batchUpdate)
# ----------------------------------------------------------------------------
def rgb(hex_color: str) -> dict:
    h = hex_color.lstrip("#")
    return {k: int(h[i:i + 2], 16) / 255 for k, i in (("red", 0), ("green", 2), ("blue", 4))}


def tint(hex_color: str, amount: float) -> str:
    """Blend a colour towards white (amount 0 = unchanged, 1 = white)."""
    h = hex_color.lstrip("#")
    parts = [int(h[i:i + 2], 16) for i in (0, 2, 4)]
    return "#" + "".join(f"{round(c + (255 - c) * amount):02x}" for c in parts)


def col_letter(idx: int) -> str:
    s = ""
    idx += 1
    while idx:
        idx, rem = divmod(idx - 1, 26)
        s = chr(65 + rem) + s
    return s


def _rng(sid, r0, r1, c0, c1):
    return {"sheetId": sid, "startRowIndex": r0, "endRowIndex": r1, "startColumnIndex": c0, "endColumnIndex": c1}


def _text(color: str = INK, **extra) -> dict:
    """Text format that always carries the sheet font (repeatCell replaces the whole textFormat)."""
    return {"fontFamily": FONT, "fontSize": FONT_SIZE, "foregroundColor": rgb(color), **extra}


def _repeat(sid, r0, r1, c0, c1, fmt):
    return {
        "repeatCell": {
            "range": _rng(sid, r0, r1, c0, c1),
            "cell": {"userEnteredFormat": fmt},
            "fields": "userEnteredFormat(" + ",".join(fmt) + ")",
        }
    }


def _merge(sid, r0, r1, c0, c1):
    return {"mergeCells": {"range": _rng(sid, r0, r1, c0, c1), "mergeType": "MERGE_ALL"}}


def _row_height(sid, r0, r1, px):
    return {"updateDimensionProperties": {"range": {"sheetId": sid, "dimension": "ROWS", "startIndex": r0, "endIndex": r1},
                                          "properties": {"pixelSize": px}, "fields": "pixelSize"}}


def _col_width(sid, c0, c1, px):
    return {"updateDimensionProperties": {"range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": c0, "endIndex": c1},
                                          "properties": {"pixelSize": px}, "fields": "pixelSize"}}


def _border(style: str, color: str) -> dict:
    return {"style": style, "color": rgb(color)}


def _rule(rng, condition, fmt):
    return rng, condition, fmt


def _text_eq(value: str) -> dict:
    return {"type": "TEXT_EQ", "values": [{"userEnteredValue": value}]}


def _formula(expr: str) -> dict:
    return {"type": "CUSTOM_FORMULA", "values": [{"userEnteredValue": expr}]}


def _sheet_setup(sid: int, accent: str) -> list:
    """Reset the tab, then set the base font, frozen header, hidden gridlines and tab colour."""
    return [
        {"repeatCell": {"range": {"sheetId": sid}, "cell": {"userEnteredFormat": {}}, "fields": "userEnteredFormat"}},
        {"repeatCell": {"range": {"sheetId": sid},
                        "cell": {"userEnteredFormat": {"textFormat": _text(), "verticalAlignment": "MIDDLE"}},
                        "fields": "userEnteredFormat(textFormat,verticalAlignment)"}},
        {"updateSheetProperties": {
            "properties": {"sheetId": sid, "gridProperties": {"frozenRowCount": ROW_DATA, "hideGridlines": True}},
            "fields": "gridProperties.frozenRowCount,gridProperties.hideGridlines"}},
        {"updateSheetProperties": {
            "properties": {"sheetId": sid, "tabColorStyle": {"rgbColor": rgb(accent)}},
            "fields": "tabColorStyle"}},
    ]


def _header_block(sid: int, width: int, accent: str) -> list:
    """Title, meta line (UID / total / last sync) and row heights."""
    reqs = [_row_height(sid, r, r + 1, px) for r, px in HEIGHTS.items()]
    reqs.append(_repeat(sid, ROW_TITLE, ROW_TITLE + 1, 0, 1, {"textFormat": _text(NAVY, bold=True, fontSize=18)}))
    reqs.append({"updateBorders": {"range": _rng(sid, ROW_TITLE, ROW_TITLE + 1, 0, width),
                                   "bottom": _border("SOLID_MEDIUM", accent)}})
    reqs.append(_repeat(sid, ROW_META, ROW_META + 1, 0, 6, {"textFormat": _text(GREY), "horizontalAlignment": "LEFT"}))
    for c in (1, 3, 5):  # the values next to each label
        fmt = {"textFormat": _text(INK, bold=True), "horizontalAlignment": "LEFT"}
        if c == 3:  # total pulls: 4326 -> 4,326 (the safety check strips , and . when reading D2)
            fmt["numberFormat"] = TOTAL_NUMBER_FORMAT
        reqs.append(_repeat(sid, ROW_META, ROW_META + 1, c, c + 1, fmt))
    return reqs


def _table_block(cfg: GameConfig, sid: int, t: int, name: str, n_data: int) -> tuple:
    """Static formatting and conditional-format rules for one banner table."""
    end = ROW_DATA + n_data
    color = cfg.sheet_banner_style.get(name, ("", "#eeeeee"))[1]
    c0 = table_start(t)
    c1 = c0 + TABLE_WIDTH
    reqs = []

    # banner title + summary: one merged, tinted cell each
    for row in (ROW_BANNER, ROW_SUMMARY):
        reqs.append(_merge(sid, row, row + 1, c0, c1))
    reqs.append(_repeat(sid, ROW_BANNER, ROW_BANNER + 1, c0, c1, {
        "backgroundColor": rgb(color), "textFormat": _text(NAVY, bold=True, fontSize=12),
        "horizontalAlignment": "LEFT", "padding": {"left": 10}}))
    reqs.append(_repeat(sid, ROW_SUMMARY, ROW_SUMMARY + 1, c0, c1, {
        "backgroundColor": rgb(tint(color, 0.6)), "textFormat": _text(GREY, italic=True, fontSize=9),
        "horizontalAlignment": "LEFT", "wrapStrategy": "WRAP", "padding": {"left": 10, "right": 6}}))
    reqs.append(_repeat(sid, ROW_HEADER, ROW_HEADER + 1, c0, c1, {
        "backgroundColor": rgb(NAVY), "textFormat": _text("#ffffff", bold=True), "horizontalAlignment": "CENTER"}))

    rules = []
    if n_data:
        reqs.append(_row_height(sid, ROW_DATA, end, DATA_ROW_HEIGHT))
        for off in (COL_RARITY, COL_PITY, COL_RESULT):
            reqs.append(_repeat(sid, ROW_DATA, end, c0 + off, c0 + off + 1, {"horizontalAlignment": "CENTER"}))
        reqs.append(_repeat(sid, ROW_DATA, end, c0 + COL_NO, c0 + COL_NO + 1, {"textFormat": _text(GREY), "horizontalAlignment": "CENTER"}))
        reqs.append(_repeat(sid, ROW_DATA, end, c0 + COL_DATE, c0 + COL_DATE + 1, {"textFormat": _text(GREY), "horizontalAlignment": "LEFT"}))
        reqs.append(_repeat(sid, ROW_DATA, end, c0 + COL_NAME, c0 + COL_NAME + 1, {"horizontalAlignment": "LEFT", "padding": {"left": 6}}))
        reqs.append({"updateBorders": {"range": _rng(sid, ROW_DATA, end, c0, c1),
                                       "innerHorizontal": _border("SOLID", LINE), "bottom": _border("SOLID", LINE)}})

        # rule order = priority: badges > coloured text > row tint > banding
        res = _rng(sid, ROW_DATA, end, c0 + COL_RESULT, c0 + COL_RESULT + 1)
        for text, bg, fg in RESULT_STYLE:
            rules.append(_rule(res, _text_eq(text), {"backgroundColor": rgb(bg), "textFormat": {"foregroundColor": rgb(fg), "bold": True}}))
        rar_rng = _rng(sid, ROW_DATA, end, c0 + COL_RARITY, c0 + COL_RARITY + 1)
        for text, fg in STAR_TEXT:
            rules.append(_rule(rar_rng, _text_eq(text), {"textFormat": {"foregroundColor": rgb(fg), "bold": True}}))

        rar, pit, first = col_letter(c0 + COL_RARITY), col_letter(c0 + COL_PITY), ROW_DATA + 1
        hard5 = cfg.hard_pity.get(name, cfg.default_hard_pity)
        late, early = int(hard5 * PITY_LATE_AT), int(hard5 * PITY_EARLY_AT)
        pit_rng = _rng(sid, ROW_DATA, end, c0 + COL_PITY, c0 + COL_PITY + 1)
        pity_is = f'AND(${rar}{first}="5★",ISNUMBER(${pit}{first})'
        rules.append(_rule(pit_rng, _formula(f"={pity_is},${pit}{first}>={late})"),
                           {"textFormat": {"foregroundColor": rgb(PITY_LATE_FG), "bold": True}}))
        rules.append(_rule(pit_rng, _formula(f"={pity_is},${pit}{first}<={early})"),
                           {"textFormat": {"foregroundColor": rgb(PITY_EARLY_FG), "bold": True}}))

        table_rng = _rng(sid, ROW_DATA, end, c0, c1)
        rules.append(_rule(table_rng, _formula(f'=${rar}{first}="5★"'), {"backgroundColor": rgb(STAR5_BG)}))
        rules.append(_rule(table_rng, _formula(f'=${rar}{first}="4★"'), {"backgroundColor": rgb(STAR4_BG)}))
        rules.append(_rule(table_rng, _formula("=ISEVEN(ROW())"), {"backgroundColor": rgb(BAND)}))

    # thin outline around the whole table, banner row to last data row
    reqs.append({"updateBorders": {"range": _rng(sid, ROW_BANNER, end, c0, c1),
                                   "top": _border("SOLID", LINE), "left": _border("SOLID", LINE),
                                   "right": _border("SOLID", LINE), "bottom": _border("SOLID", LINE)}})
    return reqs, rules


def build_format_requests(cfg: GameConfig, sid: int, n_rows: int, n_existing_rules: int = 0) -> list:
    n_data = max(n_rows - ROW_DATA, 0)
    width = n_cols(cfg)
    accent = GAME_ACCENT.get(cfg.key, NAVY)

    reqs = [{"deleteConditionalFormatRule": {"sheetId": sid, "index": 0}} for _ in range(n_existing_rules)]
    reqs += _sheet_setup(sid, accent)
    reqs += _header_block(sid, width, accent)

    rules = []
    for t, name in enumerate(cfg.sheet_banners):
        table_reqs, table_rules = _table_block(cfg, sid, t, name, n_data)
        reqs += table_reqs
        rules += table_rules
        for off, w in enumerate(COL_WIDTHS):
            reqs.append(_col_width(sid, table_start(t) + off, table_start(t) + off + 1, w))
        if t < len(cfg.sheet_banners) - 1:
            gap0 = table_start(t) + TABLE_WIDTH
            reqs.append(_col_width(sid, gap0, gap0 + GAP, GAP_WIDTH))

    for i, (rng, cond, fmt) in enumerate(rules):
        reqs.append({"addConditionalFormatRule": {"index": i, "rule": {"ranges": [rng], "booleanRule": {"condition": cond, "format": fmt}}}})
    return reqs


# ----------------------------------------------------------------------------
# Google Sheets sync
# ----------------------------------------------------------------------------
def clean_name(text) -> str:
    return re.sub(r"[\[\]\*\?:/\\]", "-", str(text)).strip()


def tab_title(cfg: GameConfig, acc, uid, used: set, gi_tab_name: str = "uid") -> str:
    """'GI - <uid>' (or 'GI - <account>') and 'HSR - <account>'."""
    if cfg.key == "GI" and gi_tab_name == "uid" and str(uid):
        suffix = str(int(uid)) if isinstance(uid, (int, float, np.integer, np.floating)) else str(uid)
    else:
        suffix = clean_name(acc) or "account"
    title = f"{cfg.sheet_prefix} - {suffix}"[:95]
    if title in used:
        title = f"{title} ({clean_name(acc)})"[:99]
    used.add(title)
    return title


def legacy_titles(acc, uid) -> list:
    """Names GI tabs had before the prefix change (account label, or 'label (uid)')."""
    base = clean_name(acc)[:90] or "account"
    return [base, f"{base} ({uid})"]


def find_renamed_gi_tab(existing: dict, cfg: GameConfig, uid, used: set):
    """An existing 'GI - <uid>' tab whose UID is the masked / unmasked form of `uid` (GACHA_MASK_UID was toggled)."""
    prefix = f"{cfg.sheet_prefix} - "
    for title in existing:
        if title.startswith(prefix) and title not in used and same_uid(title[len(prefix):], uid):
            return title
    return None


def existing_total(ws):
    try:
        raw = ws.acell(TOTAL_CELL).value
        return int(str(raw).replace(",", "").replace(".", "")) if raw else None
    except Exception:
        return None


def swap_tab(sh, old_ws, new_ws, title: str):
    """
    Put the fully written `new_ws` in place of `old_ws` under `title`.
    The old tab is renamed (not deleted) first, so if anything fails the data
    still exists under some name; it is only deleted once the new tab is live.
    """
    if old_ws is None:
        new_ws.update_title(title)
        return
    backup = f"{OLD_PREFIX}{title}"[:99]
    old_ws.update_title(backup)
    try:
        new_ws.update_title(title)
    except Exception:
        old_ws.update_title(title)  # put the old tab back
        raise
    try:
        sh.del_worksheet(old_ws)
    except Exception as exc:  # new tab is already live; just leave the leftover and say so
        log.warning(f"'{title}' updated, but the old copy '{backup}' could not be deleted: {exc}")


def write_tab(sh, cfg, grid, title, old_ws, pos, existing):
    """Write the grid + formatting into a temporary tab, then swap it in. The old tab is never touched until this succeeds."""
    tmp_title = f"{TMP_PREFIX}{title}"[:99]
    leftover = existing.pop(tmp_title, None)  # unfinished tab from an earlier failed run
    if leftover is not None:
        sh.del_worksheet(leftover)
    new_ws = sh.add_worksheet(title=tmp_title, rows=max(len(grid) + 5, 50), cols=n_cols(cfg), index=pos)
    try:
        new_ws.update(values=grid, range_name="A1")
        sh.batch_update({"requests": build_format_requests(cfg, new_ws.id, len(grid), 0)})
        swap_tab(sh, old_ws, new_ws, title)
    except Exception:
        try:  # remove the unfinished temporary tab; the old tab is still intact
            sh.del_worksheet(new_ws)
        except Exception:
            pass
        raise
    return new_ws


def _find_existing_tab(existing: dict, cfg: GameConfig, acc, uid, title: str, used: set):
    """The tab to update for this account: same title, or a legacy / masked-UID GI tab that gets renamed."""
    ws = existing.get(title)
    if ws is not None or cfg.key != "GI":
        return ws
    for old in legacy_titles(acc, uid):  # created before the "GI - ..." naming
        if old in existing and old not in used:
            ws = existing.pop(old)
            ws.update_title(title)
            existing[title] = ws
            log.info(f"renamed tab '{old}' -> '{title}'")
            return ws
    if str(uid):
        old = find_renamed_gi_tab(existing, cfg, uid, used)
        if old:
            ws = existing.pop(old)
            ws.update_title(title)
            existing[title] = ws
            log.info(f"renamed tab '{old}' -> '{title}' (UID masking changed)")
            return ws
    return None


def sync(frames, sh, include_3star=False, force=False, gi_tab_name="uid"):
    """frames: list of (GameConfig, DataFrame). Returns (tabs_written, failed_titles)."""
    synced_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    existing = {ws.title: ws for ws in sh.worksheets()}
    for t in existing:
        if t.startswith(OLD_PREFIX):
            log.warning(f"leftover backup tab '{t}' found (a previous run was interrupted); check it, then delete it by hand.")

    used, written, failed, pos = set(), 0, [], 0
    for cfg, df in frames:
        for acc in account_order(df):
            acc_df = df[df["account"] == acc]
            uid = uid_of(acc_df)
            title = tab_title(cfg, acc, uid, used, gi_tab_name)
            grid, _ = build_account_grid(cfg, acc_df, str(acc), synced_at, include_3star)

            ws = _find_existing_tab(existing, cfg, acc, uid, title, used)
            if ws is not None and not force:
                old_total = existing_total(ws)
                if old_total is not None and len(acc_df) < old_total:
                    log.warning(f"'{title}': new data has {len(acc_df):,} pulls but the sheet already has {old_total:,}. "
                                f"Nothing was changed (use --force to overwrite).")
                    pos += 1
                    continue

            try:
                existing[title] = write_tab(sh, cfg, grid, title, ws, pos, existing)
            except Exception as exc:
                log.error(f"'{title}': {exc}  (the existing tab was left unchanged)")
                failed.append(title)
                pos += 1
                continue
            log.info(f"'{title}': {len(acc_df):,} pulls synced")
            written += 1
            pos += 1
            time.sleep(1.5)  # stay well below the API rate limit

    # remove the empty default tab of a brand-new spreadsheet
    if written:
        for ws in sh.worksheets():
            if ws.title in ("Sheet1", "Sheet 1", "Lembar1") and ws.title not in used:
                try:
                    if not ws.get_all_values():
                        sh.del_worksheet(ws)
                except Exception:
                    pass
    return written, failed


# ----------------------------------------------------------------------------
# Command line
# ----------------------------------------------------------------------------
def load_secrets(path: Path) -> dict:
    """Read credentials/secret.toml (returns {} if the file does not exist)."""
    if not path.exists():
        return {}
    if tomllib is None:
        try:
            import tomli as tomllib_  # type: ignore
        except ModuleNotFoundError:
            sys.exit("Reading secret.toml needs Python 3.11+ or `pip install tomli`.")
        return tomllib_.loads(path.read_text(encoding="utf-8"))
    return tomllib.loads(path.read_text(encoding="utf-8"))


def check_service_account(info: dict):
    missing = [k for k in ("client_email", "private_key", "token_uri") if not info.get(k)]
    if missing:
        sys.exit(f"secret.toml [gcp_service_account] is missing: {', '.join(missing)}")
    if "BEGIN PRIVATE KEY" not in info["private_key"]:
        sys.exit("secret.toml: private_key is not a real key yet (it should start with "
                 "-----BEGIN PRIVATE KEY-----). Paste the value from the service-account JSON file.")


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Sync Genshin Impact and Honkai: Star Rail pull history to Google Sheets.")
    p.add_argument("--csv", "--gi-csv", dest="gi_csv", default=str(DEFAULT_CSV["GI"]), help="Genshin data_clean_gi.csv")
    p.add_argument("--hsr-csv", default=str(DEFAULT_CSV["HSR"]), help="Honkai: Star Rail data_clean_hsr.csv")
    p.add_argument("--games", default="gi,hsr", help="Comma-separated games to sync: gi, hsr (default: both)")
    p.add_argument("--gi-tab-name", choices=["uid", "account"], default="uid",
                   help="Genshin tab name: 'GI - <uid>' (default) or 'GI - <account>'")
    p.add_argument("--sheet-id", default=os.environ.get("GSHEET_ID"), help="Google Sheet id (or env GSHEET_ID)")
    p.add_argument("--secrets", default=str(DEFAULT_SECRETS), help="Path to secret.toml")
    p.add_argument("--creds", default=os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"),
                   help="Service-account JSON key (alternative to secret.toml)")
    p.add_argument("--preprocess", action="store_true", help="Run preprocess.py for each selected game first")
    p.add_argument("--include-3star", action="store_true", help="Also list 3* pulls")
    p.add_argument("--force", action="store_true", help="Overwrite tabs even if the new data has fewer pulls")
    p.add_argument("--dry-run", action="store_true", help="Build tables and print a preview; no Google access")
    return p.parse_args(argv)


def print_preview(frames, include_3star: bool, gi_tab_name: str):
    """--dry-run: print each tab's tables without touching Google."""
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    used = set()
    for cfg, df in frames:
        for acc in account_order(df):
            acc_df = df[df["account"] == acc]
            title = tab_title(cfg, acc, uid_of(acc_df), used, gi_tab_name)
            grid, counts = build_account_grid(cfg, acc_df, str(acc), stamp, include_3star)
            print(f"\n=== Tab '{title}' ({len(acc_df):,} pulls, {n_cols(cfg)} columns) ===")
            for t, (name, n) in enumerate(zip(cfg.sheet_banners, counts)):
                print(f"  {name}: {n:,} rows | {grid[ROW_SUMMARY][table_start(t)]}")
            for row in grid[ROW_HEADER:ROW_HEADER + 4]:
                print("   ", row[:6])


def open_spreadsheet(args, secrets: dict):
    """Authenticate (flag > environment > secret.toml > default key file) and open the sheet."""
    sheet_id = args.sheet_id or secrets.get("gsheet", {}).get("spreadsheet_id")
    if not sheet_id:
        sys.exit("No Google Sheet id. Set [gsheet] spreadsheet_id in credentials/secret.toml, "
                 "or pass --sheet-id / set GSHEET_ID.")

    import gspread  # imported here so --dry-run works without it

    if args.creds:
        if not Path(args.creds).exists():
            sys.exit(f"Service-account key not found: {args.creds}")
        client = gspread.service_account(filename=args.creds)
    elif os.environ.get("GCP_SERVICE_ACCOUNT_JSON"):
        try:
            info = json.loads(os.environ["GCP_SERVICE_ACCOUNT_JSON"])
        except ValueError as exc:
            sys.exit(f"GCP_SERVICE_ACCOUNT_JSON is not valid JSON: {exc}")
        client = gspread.service_account_from_dict(info)
    elif secrets.get("gcp_service_account"):
        info = dict(secrets["gcp_service_account"])
        check_service_account(info)
        client = gspread.service_account_from_dict(info)
    elif DEFAULT_CREDS.exists():
        client = gspread.service_account(filename=str(DEFAULT_CREDS))
    else:
        sys.exit(f"No credentials found. Fill in {args.secrets} (see [gcp_service_account]).")
    return client.open_by_key(sheet_id)


def main(argv=None) -> int:
    args = parse_args(argv)
    selected = [g.strip().upper() for g in args.games.split(",") if g.strip()]
    unknown = [g for g in selected if g not in GAMES]
    if unknown:
        sys.exit(f"Unknown game(s): {', '.join(unknown)}. Use gi and/or hsr.")
    csv_paths = {"GI": Path(args.gi_csv), "HSR": Path(args.hsr_csv)}

    if args.preprocess:
        for key in selected:
            print(f"Preprocessing {key.lower()} ...")
            if __package__:
                from .preprocess import main as preprocess_main
            else:
                from preprocess import main as preprocess_main
            code = preprocess_main(["--game", key.lower()])
            if code:
                sys.exit(f"preprocess failed for {key.lower()} (exit code {code}).")

    frames = []
    for key in selected:
        path = csv_paths[key]
        if not path.exists():
            log.warning(f"{GAMES[key].title}: {path} not found, skipped "
                        f"(run: python -m pipeline preprocess --games {key.lower()}, or use --preprocess).")
            continue
        frames.append((GAMES[key], load_clean(path)))
    if not frames:
        sys.exit("No data to sync: none of the selected CSV files exist.")

    if args.dry_run:
        print_preview(frames, args.include_3star, args.gi_tab_name)
        return 0

    sh = open_spreadsheet(args, load_secrets(Path(args.secrets)))
    n, failed = sync(frames, sh, include_3star=args.include_3star, force=args.force, gi_tab_name=args.gi_tab_name)
    print(f"\nDone. {n} tab(s) updated: {sh.url}")
    if failed:
        sys.exit(f"{len(failed)} tab(s) failed and were left unchanged: {', '.join(failed)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())