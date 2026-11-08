"""Backtest logic in app/backtest.py (imported the way the Streamlit app imports it)."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import backtest  # noqa: E402


def snap(month, rows, qqq=0.0, spy=0.0):
    """rows: (ticker, sub_industry, score, fwd_return_3m)."""
    return pd.DataFrame([{"month_end": pd.Timestamp(month), "ticker": t, "sub_industry": s, "score": sc,
                          "fwd_return_3m": f, "qqq_fwd_return_3m": qqq, "spy_fwd_return_3m": spy}
                         for t, s, sc, f in rows])


def test_picks_ignore_forward_return_and_incomplete_quarters_are_dropped():
    df = pd.concat([
        # Best-scored company has no forward return: still picked, reported, not replaced by the next one.
        snap("2024-03-31", [("AAA", "x", 90, np.nan), ("BBB", "y", 80, 0.10), ("CCC", "z", 70, 0.50)], qqq=0.05),
        # Holding period not complete yet (no QQQ forward return): whole quarter dropped.
        snap("2024-06-30", [("AAA", "x", 90, 0.20), ("BBB", "y", 80, 0.10)], qqq=np.nan, spy=np.nan),
    ])
    r, picks, missing = backtest.run(df, top_n=2, max_per_sub=1)
    assert list(r.index) == [pd.Timestamp("2024-03-31")]
    assert picks[0]["Holdings"] == "AAA, BBB" and missing == ["AAA (Mar 2024)"]
    assert np.isclose(r.Strategy.iloc[0], 0.10) and np.isclose(r["Equal-weight universe"].iloc[0], 0.30)


def test_max_per_sub_industry():
    df = snap("2024-03-31", [("AAA", "x", 90, 0.1), ("BBB", "x", 80, 0.2), ("CCC", "y", 70, 0.3)])
    _, picks, _ = backtest.run(df, top_n=2, max_per_sub=1)
    assert picks[0]["Holdings"] == "AAA, CCC"


def test_stats_annualises_by_date_span_and_skips_qqq_vs_itself():
    idx = pd.to_datetime(["2023-03-31", "2023-06-30", "2023-12-31"])  # Sep 2023 missing: 4 quarters of span
    r = pd.DataFrame({"Strategy": [0.1, -0.2, 0.1], "QQQ": [0.0, 0.0, 0.0]}, index=idx)
    assert backtest.years(idx) == 1.0 and len(r) != 4 * backtest.years(idx)
    t = backtest.stats(r)
    assert np.isclose(t.loc["Strategy", "Annualised return"], 1.1 * 0.8 * 1.1 - 1)
    assert np.isnan(t.loc["QQQ", "Quarters beating QQQ"]) and np.isclose(t.loc["Strategy", "Quarters beating QQQ"], 2 / 3)
    assert np.isclose(t.loc["Strategy", "Max drawdown"], 1.1 * 0.8 / 1.1 - 1)


def test_first_quarter_loss_counts_as_drawdown():
    r = pd.DataFrame({"Strategy": [-0.1, 0.5], "QQQ": [0.0, 0.0]}, index=pd.to_datetime(["2023-03-31", "2023-06-30"]))
    assert np.isclose(backtest.stats(r).loc["Strategy", "Max drawdown"], -0.1)


def test_random_portfolios_respect_the_rule():
    q = pd.to_datetime(["2023-03-31", "2023-06-30", "2023-09-30", "2023-12-31"])
    # Sub-industry x always returns 10%, y always 0%. With max 1 per sub-industry every random pick of 2
    # holds one of each, so every portfolio makes exactly 5% a quarter.
    df = pd.concat([snap(m, [("A", "x", 0, 0.1), ("B", "x", 0, 0.1), ("C", "y", 0, 0.0), ("D", "y", 0, 0.0)])
                    for m in q])
    c = backtest.random_cagrs(df, q, top_n=2, max_per_sub=1, n=50)
    assert np.allclose(c, 1.05 ** 4 - 1)
    # Without the cap the picks vary, but never beyond all-x or all-y.
    c = backtest.random_cagrs(df, q, top_n=2, max_per_sub=2, n=200)
    assert c.min() >= -1e-12 and c.max() <= 1.1 ** 4 - 1 + 1e-12 and c.std() > 0
