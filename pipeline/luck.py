"""
luck.py
=======
Luck Score formula, shared by the PNG reports (analytics_core.py) and the
dashboard (dashboard.py). Needs only pandas/numpy, so the dashboard does not have to
load matplotlib.

Both components are on a 0-100 scale where 50 means "exactly as expected":

    pity_luck  per 5*, linear in pity and anchored per banner on the expected pity
               E = 100 / consolidated 5* rate (e.g. 62.5 at 1.6%):
                   pity_luck = clip(50 + 50 * (E - pity) / (E - 1), 0, 100)
                   -> pull 1 = 100, pity E = 50, later = lower (~28 at pity 90 on a 1.6% banner)
               averaged over all 5*. Being linear, its average over a player with
               exactly the expected pity is exactly 50 (verified by simulation).
               Banners without an `expected_rate_5` entry (e.g. Beginners) are left out.
    win_luck   per account, from the actual and the expected 5* rate-up win rate.
               The expected rate is taken PER PULL from the banner and the pull date
               (rateup_expected): e.g. Genshin Character 50% before 5.0 and 55.17% from
               5.0 (Capturing Radiance, community model), Weapon/Light Cone 75%:
                   0 wins -> 0,   expected rate -> 50,   all wins -> 100
    luck_score = 0.6 * pity_luck + 0.4 * win_luck   (re-weighted if one is missing)

An account with fewer than MIN_LUCK_5STAR scored 5* is flagged `small_sample`.
"""

import numpy as np
import pandas as pd

if __package__:  # imported as part of the package (dashboard.py) ...
    from .config import GameConfig
else:  # ... or run as a script from pipeline/
    from config import GameConfig

PITY_WEIGHT = 0.6
WIN_WEIGHT = 0.4
MIN_LUCK_5STAR = 5  # fewer scored 5* than this -> the score is shown as a small sample


def _on_or_after(dt: pd.Series, start: str) -> pd.Series:
    """dt >= start (date string), for naive and timezone-aware datetime columns alike."""
    ts = pd.Timestamp(start)
    tz = getattr(dt.dt, "tz", None)
    if tz is not None:
        ts = ts.tz_localize(tz)
    return dt >= ts


def _eras(cfg: GameConfig) -> dict:
    return getattr(cfg, "rateup_eras", None) or {}


def rateup_expected(df: pd.DataFrame, cfg: GameConfig) -> pd.Series:
    """Expected rate-up win chance (%) per row: `rateup_chance` of the banner, replaced by the
    `rateup_eras` value for pulls on/after an era's start date. NaN for banners without a rate-up."""
    banner = df["banner_type"].astype(object)
    out = pd.to_numeric(banner.map(cfg.rateup_chance), errors="coerce").astype(float)
    eras = _eras(cfg)
    if eras and len(df) and "datetime" in df.columns:   # without dates, the banner's base chance is used
        dt = pd.to_datetime(df["datetime"])
        for b, periods in eras.items():
            is_b = banner.eq(b)
            for start, pct, _label in sorted(periods):
                out = out.mask(is_b & _on_or_after(dt, start), float(pct))
    return out


def rateup_era(df: pd.DataFrame, cfg: GameConfig) -> pd.Series:
    """Era label per row ("" for banners without eras, "before <date>" before the first era)."""
    banner = df["banner_type"].astype(object)
    out = pd.Series("", index=df.index, dtype=object)
    eras = _eras(cfg)
    if eras and len(df) and "datetime" in df.columns:
        dt = pd.to_datetime(df["datetime"])
        for b, periods in eras.items():
            periods = sorted(periods)
            is_b = banner.eq(b)
            out = out.mask(is_b, f"before {periods[0][0]}")
            for start, _pct, label in periods:
                out = out.mask(is_b & _on_or_after(dt, start), label)
    return out


def pity_luck_values(pity, expected) -> np.ndarray:
    """Pity luck per 5* on a 0-100 scale: 100 at pull 1, 50 at the `expected` pity, linear in between and beyond."""
    p = np.maximum(np.asarray(pity, dtype=float), 1.0)
    exp = np.maximum(np.asarray(expected, dtype=float), 1.0 + 1e-9)
    return np.clip(50 + 50 * (exp - p) / (exp - 1), 0, 100)


def win_luck_value(actual_pct: float, expected_pct: float) -> float:
    """Rate-up win luck on a 0-100 scale: 0 at no wins, 50 at the expected win rate, 100 at all wins."""
    if not (pd.notna(actual_pct) and pd.notna(expected_pct)) or expected_pct <= 0:
        return float("nan")
    if actual_pct <= expected_pct or expected_pct >= 100:
        return 50 * actual_pct / expected_pct
    return 50 + 50 * (actual_pct - expected_pct) / (100 - expected_pct)


def compute_luck(df: pd.DataFrame, cfg: GameConfig) -> pd.DataFrame:
    five = df[df["is_5star"]].copy()
    banner = five["banner_type"].astype(object)
    rate = pd.to_numeric(banner.map(getattr(cfg, "expected_rate_5", {}) or {}), errors="coerce")
    keep = (rate.notna() & five["pity"].notna()).to_numpy()   # banners without an expected rate are not scored
    five, rate = five[keep].copy(), rate[keep]                 # positional, safe with a duplicated index
    five["pity_luck"] = pity_luck_values(five["pity"], 100.0 / rate)
    pity_by_acc = five.groupby("account")["pity_luck"].mean()
    n5_by_acc = five.groupby("account").size()

    dec = df[(df["rarity"] == 5) & df["win_50_50"].isin(["Win", "Lose"])].copy()
    dec["is_win"] = (dec["win_50_50"] == "Win").astype(float) * 100.0
    # expected per pull (banner + date), so pulls before and after a rule change are each judged by their own rate
    dec["expected"] = rateup_expected(dec, cfg).fillna(50.0)
    actual_by_acc = dec.groupby("account")["is_win"].mean()
    expected_by_acc = dec.groupby("account")["expected"].mean()
    ndec_by_acc = dec.groupby("account").size()

    rows = []
    for acc in df["account"].unique():
        pity_luck = pity_by_acc.get(acc, float("nan"))
        actual = actual_by_acc.get(acc, float("nan"))
        expected = expected_by_acc.get(acc, float("nan"))
        win_luck = win_luck_value(actual, expected)
        n5 = int(n5_by_acc.get(acc, 0))

        parts = []
        if pd.notna(pity_luck):
            parts.append((pity_luck, PITY_WEIGHT))
        if pd.notna(win_luck):
            parts.append((win_luck, WIN_WEIGHT))
        score = sum(v * w for v, w in parts) / sum(w for _, w in parts) if parts else float("nan")

        rows.append({
            "account": acc,
            "avg_pity_luck": round(pity_luck, 1) if pd.notna(pity_luck) else None,
            "win_rate_5star_pct": round(actual, 1) if pd.notna(actual) else None,
            "expected_win_rate_pct": round(expected, 1) if pd.notna(expected) else None,
            "win_rate_luck": round(win_luck, 1) if pd.notna(win_luck) else None,
            "luck_score": round(score, 1) if pd.notna(score) else None,
            "n_5star": n5,                                  # 5* that count towards pity luck
            "n_decisive": int(ndec_by_acc.get(acc, 0)),     # Win/Lose outcomes behind win luck
            "small_sample": n5 < MIN_LUCK_5STAR,
        })
    return pd.DataFrame(rows).sort_values("luck_score", ascending=False).reset_index(drop=True)