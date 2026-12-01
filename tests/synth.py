"""Synthetic Genshin-like pull history for tests (true rules: soft-pity hazard, 50/50 before 5.0, Radiance reset model after)."""
import numpy as np
import pandas as pd

P_WIN = [0.5, 0.5, 0.75, 1.0]


def hazard(pity, base, soft, step, hard):
    return 1.0 if pity >= hard else min(1.0, base + max(0, pity - soft + 1) * step)


def simulate(accounts=("Main", "Alt"), n_pulls=1500, start="2023-06-01", end="2025-06-01", seed=0):
    rng = np.random.default_rng(seed)
    rows = []
    t0, t1 = pd.Timestamp(start), pd.Timestamp(end)
    for acc in accounts:
        times = np.sort(rng.uniform(t0.value, t1.value, n_pulls))
        banners = rng.choice(["Character Event", "Weapon Event", "Standard"], n_pulls, p=[0.6, 0.2, 0.2])
        state = {b: dict(pity=0, guar=False, k=0) for b in ("Character Event", "Weapon Event", "Standard")}
        for i, (t, b) in enumerate(zip(times, banners)):
            st_ = state[b]
            st_["pity"] += 1
            params = (0.007, 63, 0.07, 80) if b == "Weapon Event" else (0.006, 74, 0.06, 90)
            dt = pd.Timestamp(int(t))
            if rng.random() < hazard(st_["pity"], *params):
                res = None
                if b != "Standard":
                    if st_["guar"]:
                        res, st_["guar"] = "Guaranteed", False
                    else:
                        if b == "Weapon Event":
                            p = 0.75
                        elif dt >= pd.Timestamp("2024-08-28"):
                            p = P_WIN[st_["k"]]
                        else:
                            p = 0.5
                        won = rng.random() < p
                        res = "Win" if won else "Lose"
                        st_["guar"] = not won
                        if b == "Character Event" and dt >= pd.Timestamp("2024-08-28"):
                            st_["k"] = 0 if won else min(st_["k"] + 1, 3)
                rows.append((acc, b, dt, i, 5, st_["pity"], res))
                st_["pity"] = 0
            else:
                rows.append((acc, b, dt, i, 3, np.nan, None))
    df = pd.DataFrame(rows, columns=["account", "banner_type", "datetime", "seq", "rarity", "pity", "win_50_50"])
    df["is_5star"] = df["rarity"].eq(5)
    df["is_4star"] = False
    df["is_3star"] = df["rarity"].eq(3)
    df["item_name"] = np.where(df["is_5star"], "Five", "Three")
    df["item_id"] = range(len(df))
    df["item_category"] = "character"
    df["date"] = df["datetime"].dt.date
    df["year_month"] = df["datetime"].dt.to_period("M").astype(str)
    df["pull_number"] = df["seq"]
    return df
