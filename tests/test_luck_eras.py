import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import numpy as np
import pandas as pd
from pipeline.config import GI, HSR
from pipeline.luck import compute_luck, rateup_expected, rateup_era
from analytics.metrics import build_summary_stats
from synth import simulate


def test_rateup_expected_by_date():
    df = pd.DataFrame({"banner_type": ["Character Event"] * 3 + ["Weapon Event", "Standard"],
                       "datetime": pd.to_datetime(["2024-08-27 23:59", "2024-08-28 00:00", "2025-01-01 00:00", "2025-01-01 00:00", "2025-01-01 00:00"])})
    assert rateup_expected(df, GI).tolist()[:4] == [50.0, 55.17, 55.17, 75.0]
    assert np.isnan(rateup_expected(df, GI).iloc[4])
    assert rateup_era(df, GI).tolist() == ["before 2024-08-28", "Radiance (5.0+)", "Radiance (5.0+)", "", ""]
    # timezone-aware column works too, HSR has no eras
    tz = df.assign(datetime=df["datetime"].dt.tz_localize("Asia/Jakarta"))
    assert rateup_expected(tz, GI).tolist()[:2] == [50.0, 55.17]
    assert rateup_expected(df, HSR).iloc[:3].tolist() == [50.0, 50.0, 50.0]


def test_luck_unbiased_on_true_rules():
    """Averaged over many simulated accounts, win luck and pity luck sit near 50 (no Radiance bias any more)."""
    win, pity = [], []
    for seed in range(40):
        df = simulate(accounts=("A",), n_pulls=2000, seed=seed)
        r = compute_luck(df, GI).iloc[0]
        win.append(r["win_rate_luck"]); pity.append(r["avg_pity_luck"])
    assert abs(np.mean(win) - 50) < 3, np.mean(win)
    assert abs(np.mean(pity) - 50) < 4, np.mean(pity)


def test_sample_columns_and_beginners_excluded():
    df = simulate(n_pulls=300, seed=1)
    extra = df[df["is_5star"]].head(1).assign(banner_type="Beginners", account="Main", seq=-1)
    luck = compute_luck(pd.concat([df, extra]), GI)
    main = luck.set_index("account").loc["Main"]
    n5 = int(df[(df.account == "Main") & df.is_5star].shape[0])
    assert main["n_5star"] == n5          # the Beginners 5* is not counted
    assert main["small_sample"] == (n5 < 5)
    tiny = compute_luck(df[df.account.eq("Alt")].head(150), GI).iloc[0]
    assert tiny["small_sample"]


def test_summary_stats_expected_uses_dates():
    df = simulate(n_pulls=1500, seed=2)
    s = build_summary_stats(df, GI)
    assert 50 < s["expected"] < 75 and s["luck_n5"] > 0 and "luck_small_sample" in s
