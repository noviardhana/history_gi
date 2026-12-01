"""Textual interpretation helpers for dashboard sections and charts.

Every description states WHAT is measured, HOW it is estimated and HOW to read it, in neutral
statistical language. Wording must stay in sync with the estimators in dashboard.py:

    * Hazard Rate   - discrete hazard per pull with right-censoring and Wilson 95% intervals
    * Pity CDF      - Kaplan-Meier estimate (unfinished streak is censored, not dropped)
    * Rolling mean  - moving average with a +/- 2 standard-error band around the expected value
    * Luck Score    - 60% pity efficiency + 40% rate-up win luck, 50 = as expected
"""
import html

import streamlit as st

# ----------------------------------------------------------------------------
# Section-level descriptions (shown next to each section title)
# ----------------------------------------------------------------------------
SECTION_MEANINGS = {
    "Total Pulls & Account Progress":
        "Descriptive summary of pull volume and the observed rarity composition (3★/4★/5★) of each account.",
    "5★ Pity Distribution":
        "Empirical distribution of the number of pulls needed to obtain a 5★, per banner, with a Kaplan-Meier "
        "cumulative curve that accounts for the unfinished streak.",
    "Hazard Rate":
        "Estimated probability of a 5★ on a given pull, conditional on none having occurred yet (discrete hazard), "
        "with 95% Wilson confidence intervals.",
    "4★ Pity Distribution":
        "Empirical distribution of the number of pulls needed to obtain a 4★, per banner.",
    "5★ Pity Timeline":
        "Chronological record of the pity at which each 5★ was obtained, grouped by 50-50 outcome.",
    "5★ Actual vs Expected":
        "Observed cumulative 5★ count compared with the expectation implied by each banner's consolidated rate.",
    "Rolling Pulls per 5★":
        "Moving average of the pity of the last N 5★, tested against the expected value with a ±2 standard-error band.",
    "50-50 Win/Lose":
        "Observed rate-up outcomes (Win, Lose, Guaranteed) and the win proportion among decisive outcomes, "
        "compared with the expected rate-up probability.",
    "Banner Performance":
        "Comparison of volume, mean pity per 5★ and rate-up win proportion across banners, against expected values.",
    "Luck Score":
        "Composite index of pity efficiency (60%) and rate-up win luck (40%) relative to expectation; 50 means "
        "the account performed exactly as expected.",
    "Pull History":
        "Chronological list of every 5★ and 4★ obtained, with banner and item-type filters.",
}


def section_meaning(title: str, fallback: str = "") -> str:
    if title in SECTION_MEANINGS:
        return SECTION_MEANINGS[title]
    if title.endswith(" Timeline") and title.split(" ", 1)[0] in {"Wish", "Warp"}:
        return ("Time series of monthly pull volume by banner, plus the number of 5★ and 4★ obtained per month.")
    if title.startswith("Top Character &"):
        return "Frequency table of the most commonly obtained 4★ and 5★ characters and weapons / Light Cones."
    if title.startswith("Latest 5★"):
        return "The most recent 5★ obtained on each banner, newest first, with pity and 50-50 outcome."
    return fallback


def section_header(title: str, subtitle: str = ""):
    meaning = section_meaning(title, subtitle)
    sub = f'<span class="gx-section-subtitle">What it shows: {html.escape(meaning)}</span>' if meaning else ""
    st.markdown(
        f'<div class="gx-section"><span class="gx-section-title">{html.escape(title)}</span>{sub}</div>',
        unsafe_allow_html=True,
    )


# ----------------------------------------------------------------------------
# Chart-level descriptions (shown under each chart)
# ----------------------------------------------------------------------------
CHART_MEANINGS = {
    "total_pull":
        "Share of 3★, 4★ and 5★ results within each account's pulls (100% stacked), which compares rarity "
        "composition independently of total volume.",
    "timeline":
        "Number of pulls per calendar month, stacked by banner; the label above each bar is the monthly total.",
    "timeline_5star":
        "Number of 5★ obtained per calendar month, stacked by banner; the label above each bar is the monthly total.",
    "timeline_4star":
        "Number of 4★ obtained per calendar month, stacked by banner; the label above each bar is the monthly total.",
    "pity_cdf":
        "Kaplan-Meier estimate of the cumulative share of 5★ obtained by each pity level. The unfinished streak is "
        "treated as right-censored rather than discarded; a steeper curve indicates 5★ arriving at more consistent, "
        "earlier pity.",
    "pity_timeline":
        "Each point is one 5★: the X-axis is the date and the Y-axis the pity at which it was obtained; colour "
        "encodes the 50-50 outcome.",
    "exp_cum":
        "Cumulative observed 5★ count (solid) against the cumulative expectation, i.e. the sum of the consolidated "
        "per-pull rate over all pulls (dashed).",
    "exp_gap":
        "Observed minus expected cumulative 5★. Positive values mean more 5★ than expected at that date; deviations "
        "of a few 5★ in either direction are within ordinary sampling variability.",
    "rolling":
        "Dots are the pity of each 5★; the line is the moving average over the last N 5★. The dotted line is the "
        "expected pulls per 5★ (1 ÷ consolidated rate) and the shaded band is the expected value ±2 standard errors, "
        "so a line outside the band indicates a notable deviation.",
    "wl_stack":
        "Counts of rate-up outcomes (Win, Lose, Guaranteed) for each banner and rarity.",
    "wl_rate":
        "Proportion of Wins among decisive outcomes (Win and Lose only; Guaranteed excluded). The marker is the "
        "expected rate-up probability; bars with a small n are faded because the proportion is unstable.",
    "luck":
        "Pity efficiency, rate-up win luck and the composite Luck Score per account; 50 is the neutral value and "
        "scores based on few 5★ are flagged as a small sample.",
    "banner_total":
        "Total number of pulls recorded on each banner, showing how activity is distributed.",
    "banner_eff":
        "Mean pity of the 5★ obtained on each banner (lower is better). The unfinished streak is excluded and the "
        "marker is the expected pulls per 5★ (1 ÷ consolidated rate).",
    "banner_wr":
        "Proportion of Wins among decisive 5★ rate-up outcomes per banner; the marker is the expected rate-up "
        "probability and faded bars have a small n.",
}


def chart_meaning(name: str) -> str:
    if name in CHART_MEANINGS:
        return CHART_MEANINGS[name]
    if name.startswith("pity4_"):
        return ("Empirical distribution of the pity at which each 4★ was obtained on this banner (one bar per pull); "
                "the dashed line is the mean and a tall bar at the guarantee pull reflects 4★ obtained through the guarantee.")
    if name.startswith("pity_"):
        return ("Empirical distribution of the pity at which each 5★ was obtained on this banner: histogram (5 pulls per bar) "
                "with a kernel density curve; the dashed line is the mean, the dotted line the hard pity.")
    if name.startswith("hazard_"):
        return ("Estimated probability of a 5★ on a pull given none yet (events ÷ pulls at risk), per bucket of pulls, "
                "with 95% Wilson intervals. The unfinished streak counts as at risk; faded bars have a small at-risk "
                "sample and the hard-pity pull is excluded because it is a guarantee.")
    if name.startswith("top_"):
        return "Frequency of the most commonly obtained items; bar length is the count and colour encodes rarity."
    return "Summary of the data matching the account, banner and date filters above."