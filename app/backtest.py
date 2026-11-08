"""Backtest logic behind pages/4_Backtest.py. No Streamlit import, so it can be unit tested."""
import numpy as np
import pandas as pd


def run(df: pd.DataFrame, top_n: int, max_per_sub: int):
    """df: scored quarter-end rows. Returns (quarterly returns by month_end, picks, chosen tickers with no
    forward return). Only quarters whose holding period is complete are used; picks come from every scored company."""
    rows, picks, missing = [], [], []
    for month, snap in df[df.qqq_fwd_return_3m.notna()].groupby("month_end"):
        chosen = (snap.sort_values("score", ascending=False)
                  .groupby("sub_industry", group_keys=False).head(max_per_sub).head(top_n))
        missing += [f"{t} ({month:%b %Y})" for t in chosen.ticker[chosen.fwd_return_3m.isna()]]
        rows.append({"month_end": month, "Strategy": chosen.fwd_return_3m.mean(),
                     "Equal-weight universe": snap.fwd_return_3m.mean(),
                     "QQQ": snap.qqq_fwd_return_3m.iloc[0], "SPY": snap.spy_fwd_return_3m.iloc[0]})
        picks.append({"Rebalance": f"{month:%b %Y}", "Holdings": ", ".join(chosen.ticker),
                      "Next 3m return": chosen.fwd_return_3m.mean()})
    r = pd.DataFrame(rows, columns=["month_end", "Strategy", "Equal-weight universe", "QQQ", "SPY"])
    return r.set_index("month_end").dropna(), picks, missing


def years(idx: pd.DatetimeIndex) -> float:
    """Span of quarters indexed by quarter-end month, each holding for the following 3 months."""
    return ((idx[-1].year - idx[0].year) * 12 + idx[-1].month - idx[0].month + 3) / 12


def stats(r: pd.DataFrame) -> pd.DataFrame:
    y, out = years(r.index), {}
    for c in r.columns:
        value = pd.concat([pd.Series([1.0]), (1 + r[c]).cumprod()], ignore_index=True)  # include starting capital
        out[c] = {"Final value of $10,000": 10_000 * value.iloc[-1],
                  "Annualised return": value.iloc[-1] ** (1 / y) - 1,
                  "Annualised volatility": r[c].std() * np.sqrt(4),
                  "Max drawdown": (value / value.cummax() - 1).min(),
                  "Quarters beating QQQ": np.nan if c == "QQQ" else (r[c] > r.QQQ).mean()}
    return pd.DataFrame(out).T


def random_cagrs(df: pd.DataFrame, quarters, top_n: int, max_per_sub: int, n: int = 500, seed: int = 0) -> np.ndarray:
    """Annualised return of n portfolios picked at random under the same rule (top_n names, at most max_per_sub
    per sub-industry, same quarters). Separates what the scoring adds from what the universe itself returned."""
    quarters = pd.DatetimeIndex(quarters)  # callers may pass a tuple (hashable for st.cache_data)
    rng = np.random.default_rng(seed)
    growth = np.ones(n)
    for _, g in df[df.month_end.isin(quarters)].groupby("month_end"):
        ret, sub = g.fwd_return_3m.to_numpy(), pd.factorize(g.sub_industry)[0]
        for i in range(n):
            taken, used = [], np.zeros(sub.max() + 1, dtype=int)
            for j in rng.permutation(len(ret)):
                if used[sub[j]] < max_per_sub:
                    used[sub[j]] += 1
                    taken.append(j)
                    if len(taken) == top_n:
                        break
            growth[i] *= 1 + np.nanmean(ret[taken])
    return growth ** (1 / years(quarters)) - 1
