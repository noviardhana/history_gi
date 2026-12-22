<div align="center">

# 🎲 Gacha Analytics

### Genshin Impact & Honkai: Star Rail

Analytics, an interactive dashboard and an optional auto-updating Google Sheet built from your gacha history.

[![Live demo](https://img.shields.io/badge/Live_demo-open-FF4B4B?style=for-the-badge&logo=streamlit&logoColor=white)](https://mygacha-mihoyo.streamlit.app/)

![Python](https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white)
![Streamlit](https://img.shields.io/badge/Dashboard-Streamlit-FF4B4B?logo=streamlit&logoColor=white)
![Plotly](https://img.shields.io/badge/Charts-Plotly-3F4F75?logo=plotly&logoColor=white)
![CI](https://img.shields.io/badge/CI-GitHub_Actions-2088FF?logo=githubactions&logoColor=white)

[Features](#-features) · [Quick Start](#-quick-start) · [Outputs](#-outputs) · [Automation](#-automation-github-actions) · [Troubleshooting](#-troubleshooting)

</div>

---

| Game | Source | Accounts |
|---|---|---|
| Genshin Impact | [Paimon.moe](https://paimon.moe) export (JSON) | One per UID |
| Honkai: Star Rail | [StarRailStation](https://starrailstation.com) backup (`.dat`) | One per profile |

<details>
<summary><b>Full table of contents</b></summary>

- [Features](#-features)
- [Quick Start](#-quick-start)
- [Project Structure](#-project-structure)
- [Outputs](#-outputs)
- [Automation](#-automation-github-actions)
- [Google Sheets Sync](#-google-sheets-sync-optional)
- [Testing](#-testing)
- [Security & Privacy](#-security--privacy)
- [Troubleshooting](#-troubleshooting)
- [Credits](#-credits)

</details>

## ✨ Features

| Feature | Description |
|---|---|
| **Analytics** | Pulls by rarity, monthly timeline, 5★ pity, 50/50 win rate, top items, Luck Score |
| **Dashboard** (Streamlit) | Game picker, filters (account, banners, date range), KPIs, banner pity meters, analysis tabs (pity, hazard rate, luck, 50/50, items, history), CSV export |
| **Google Sheets** (optional) | One tab per account, one table per banner |
| **CI** | GitHub Actions rebuilds data and outputs whenever a new export is pushed |

## 🚀 Quick Start

**1. Install dependencies**

```bash
pip install -r requirements.txt
```

**2. Export your data** and save it in `data/`:

| Game | How to export | Save as |
|---|---|---|
| Genshin | Paimon.moe → **Wish Counter → Export Data** | `data/paimon-moe-local-data.json` |
| Star Rail | StarRailStation backup | `data/starrailstation-backup_YYYY-MM-DD.dat` |

**3. Run the pipeline** from the project root:

```bash
python -m pipeline all --no-sync          # fetch -> preprocess -> analytics
streamlit run dashboard.py                # http://localhost:8501
```

### Pipeline commands

| Command | Effect |
|---|---|
| `python -m pipeline all` | All stages, including Google Sheets sync when credentials exist |
| `python -m pipeline all --dry-run` | Print what would run |
| `python -m pipeline preprocess --games gi` | One stage (`fetch`, `preprocess`, `analytics`, `sync`) and/or one game |

Games are detected from the files in `data/`. CI runs the Python version in `runtime.txt` (3.13).

## 📁 Project Structure

<details>
<summary><b>Show file tree</b></summary>

```
.
├── dashboard.py              # Streamlit dashboard (UI and chart assembly)
├── charts.py                 # reusable Plotly chart helpers
├── components.py             # reusable HTML/UI helpers (KPI cards, badges)
├── insights.py               # "what it shows" texts for sections and charts
├── analytics/                # UI-independent data layer used by the dashboard
│   ├── __init__.py
│   ├── data_loader.py        # CSV loading, normalization, integrity checks
│   ├── filters.py            # account / banner / date filters
│   └── metrics.py            # current pity, rate-up stats, summary stats
├── pipeline/                 # data and analytics scripts
│   ├── __init__.py
│   ├── __main__.py           # `python -m pipeline ...`
│   ├── config.py             # pity rules, banners, colours, paths, timezone
│   ├── luck.py               # Luck Score formula
│   ├── utils.py              # logging, lookup download/validation, UID masking
│   ├── fetch_lookup.py       # item id -> name / rarity        (--game gi|hsr)
│   ├── preprocess.py         # raw export -> clean CSV         (--game gi|hsr)
│   ├── analytics_core.py     # clean CSV -> outputs/           (--game gi|hsr)
│   └── sync_gsheet.py        # clean CSV -> Google Sheet (optional)
├── tests/                    # pytest suite, fixtures/lzstring_cases.json, smoke_dashboard.py
├── data/                     # exports, lookups, clean CSVs
├── outputs/                  # generated charts and tables (gi/, hsr/)
├── credentials/              # secret.toml (git-ignored)
├── requirements.txt / requirements-dev.txt
├── pytest.ini                # test paths and import paths
├── runtime.txt               # Python version used by CI
└── .github/workflows/cml.yml
```

</details>

`pipeline/` produces the data and the PNG/CSV reports; `analytics/`, `charts.py`, `components.py` and `insights.py` are used only by the dashboard. `pipeline/config.py` is the single source of truth for per-game settings.

### Stage order

```mermaid
flowchart LR
    F[fetch] --> P[preprocess] --> A[analytics] --> S[sync]
```

Each module handles both games; pick one with `--game gi|hsr` (`python -m pipeline` does this for you).

## 📊 Outputs

- **Clean data:** `data/data_clean_gi.csv`, `data/data_clean_hsr.csv`
- **Analytics:** `outputs/gi/` and `outputs/hsr/`, each insight as a `.csv` + `.png` pair:

| # | Insight |
|---|---|
| 01 | Total pulls and account progress |
| 02 | Timeline |
| 03 | 5★ pity distribution |
| 04 | 50/50 win/lose |
| 05 | Top characters and weapons / light cones |
| 06 | Banner performance |
| 07 | Luck Score |
| 08 | Radiance check (Genshin only) |

### Luck Score

Both components use a 0–100 scale where **50 means exactly as expected**. The formula lives in `pipeline/luck.py` and is shared by the PNG reports and the dashboard.

```text
Luck Score = 0.6 × pity luck + 0.4 × rate-up win luck
```

The score is re-weighted if one component is missing.

- **Pity luck:** per 5★, `50 + 50 × (E − pity) / (E − 1)` limited to 0–100, where `E = 100 / expected_rate_5` of the banner (62.5 for a 1.6% banner). Pull 1 scores 100, pity `E` scores 50. Banners without an `expected_rate_5` entry (Beginners) are not scored.
- **Rate-up win luck:** 0 with no wins, 50 at the banner's official rate-up chance (50% character, 75% weapon / light cone), 100 with every 50/50 won.

| Score | Dashboard label |
|---|---|
| Above 70 | Very lucky |
| 55–70 | Above average |
| 45–55 | About average |
| Below 45 | Below average |

### Banner rules (`pipeline/config.py`)

<details>
<summary><b>Show banner rules</b></summary>

- `hard_pity` is the official 5★ guarantee. `pull_limit` is the maximum number of pulls a banner allows (Beginners: 20 wishes in Genshin, 50 warps in Star Rail); it is not a pity.
- Banners in `pity_card_banners` get a pity meter; Beginners banners do not.
- Current pity, lifetime pulls and hazard-rate exposure use the full history of the selected account(s); only the historical charts follow the date filter.
- Banner efficiency (dashboard and `06_banner_performance.png`) is the mean pity of the 5★ obtained, so the unfinished streak after the last 5★ is not counted. The dashboard does not rank banners with fewer than 3 5★.
- Banners with a `pull_limit` show that limit in the pity distribution plots and in the Google Sheet summary (`limit 20 pulls`) instead of a hard-pity line.

</details>

### Module options

Modules accept extra options when run directly, for example `python pipeline/preprocess.py --game gi --uid ... --mask-uid` and `--game hsr --profile ... --input ...`. Timestamps are written in `DEFAULT_TZ` (`pipeline/config.py`, default `Asia/Jakarta`).

## 🤖 Automation (GitHub Actions)

`.github/workflows/cml.yml` runs manually from the **Actions** tab, or when any of these is pushed to `main`:

- An export
- `pipeline/`, `analytics/`, `tests/`
- `dashboard.py`, `charts.py`, `components.py`, `insights.py`
- `requirements*.txt`, `pytest.ini`, `runtime.txt`
- The workflow file

**Workflow steps**

1. Install dependencies and run the tests (a failure stops the run before any data changes).
2. `python -m pipeline all --no-sync`: detect exports, fetch lookups, preprocess, analytics.
3. Smoke-test the dashboard (`tests/smoke_dashboard.py`).
4. Commit `data/` and `outputs/` to `main` (`[skip ci]`); the run fails if the push does not succeed.
5. Sync to Google Sheets (optional, key read from the `GCP_SERVICE_ACCOUNT_JSON` secret) and post a report as a commit comment.

Actions are pinned to a commit SHA; update the SHA by hand to upgrade an action.

| Setting | Purpose |
|---|---|
| Secrets `GSHEET_ID`, `GCP_SERVICE_ACCOUNT_JSON` | Enable the Google Sheets sync (skipped without them) |
| Variable `GACHA_MASK_UID=1` | Mask the Genshin UID in `data_clean_gi.csv` |

In a private repository the report links to charts instead of embedding them.

### Updating data

```bash
git pull --rebase origin main
# replace or add the export in data/
git add data/ && git commit -m "update gacha data" && git push
```

## 📗 Google Sheets Sync (optional)

1. Create a Google Sheet and copy its ID.
2. In Google Cloud, enable the **Google Sheets API** and create a **service account** with a JSON key.
3. Share the Sheet with the service account's `client_email` as **Editor**.
4. Create `credentials/secret.toml` (git-ignored):

```toml
[gsheet]
spreadsheet_id = "<sheet id>"

[gcp_service_account]
# paste the fields of the JSON key here
```

5. Run the sync:

```bash
python pipeline/sync_gsheet.py --preprocess   # raw data -> CSV -> Sheet
python pipeline/sync_gsheet.py --dry-run      # preview, no Google access
```

> **Note:** Existing data is never deleted. A tab is replaced only after the new content is fully written, and skipped if the new export has fewer pulls (`--force` overrides).

## 🧪 Testing

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

<details>
<summary><b>Show test coverage</b></summary>

The suite covers:

- Star Rail backup decoder (against `tests/fixtures/lzstring_cases.json`)
- Star Rail and Genshin preprocessing
- Luck Score and Radiance model
- Lookup parsing and validation
- UID masking and Google Sheets tab matching
- Game configs and the pipeline runner

</details>

`tests/smoke_dashboard.py` is not collected by pytest; CI runs it as a separate step.

## 🔒 Security & Privacy

> **Warning**
> - Never commit the service-account key; `credentials/` must stay in `.gitignore`.
> - The Paimon.moe export and `data_clean_gi.csv` contain your Genshin UID. For a public repository, use a private repo or mask the UID with `--mask-uid` / `GACHA_MASK_UID=1`. Masking affects only the generated output, not the raw export in `data/`.
> - If a key leaks, delete it in Google Cloud and create a new one.

## 🔧 Troubleshooting

| Issue | Fix |
|---|---|
| "No export found" | Put an export in `data/` or pass `--games gi` / `--games hsr` |
| `FileNotFoundError` for lookup | Run `python -m pipeline fetch` first |
| Rows without rarity / name mapping | New item: re-run `python -m pipeline fetch`, then `preprocess` |
| `ModuleNotFoundError: pipeline` / `analytics` | Run `streamlit run dashboard.py` from the project root |
| `git push` rejected | `git pull --rebase origin main`, then push |
| `403` / `SpreadsheetNotFound` | Share the Sheet with `client_email` as Editor and enable the Sheets API |
| Streamlit Cloud "file not found" | Set the app's main file to `dashboard.py` |

## 🙏 Credits

Genshin data from [Paimon.moe](https://github.com/MadeBaruna/paimon-moe); Star Rail data from [StarRailStation](https://starrailstation.com). Genshin Impact and Honkai: Star Rail are trademarks of HoYoverse/miHoYo. This is an independent, unaffiliated project.
