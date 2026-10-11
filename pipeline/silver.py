"""Bronze -> Silver. Each function rebuilds its Silver tables from the newest Bronze pulls
(every pull contains full history, so a rebuild is cheap and reprocessing costs no API quota)."""
from datetime import date, timedelta

import pandas as pd

from pipeline.lake import bronze_files, get_json, latest_bronze, seed, write_silver

START = date(2015, 1, 1)  # 2016+ analysis, 2015 warm-up for YoY / 52-week windows
SEC_FORMS = {"10-K", "10-Q", "10-K/A", "10-Q/A"}


def prices() -> None:
    rows = []
    for ticker, path in latest_bronze("alpha_vantage/weekly_adjusted").items():
        for d, v in get_json(path)["Weekly Adjusted Time Series"].items():
            rows.append((ticker, date.fromisoformat(d), float(v["1. open"]), float(v["2. high"]),
                         float(v["3. low"]), float(v["4. close"]), float(v["5. adjusted close"]),
                         int(v["6. volume"]), float(v["7. dividend amount"])))
    df = pd.DataFrame(rows, columns=["ticker", "week_date", "open", "high", "low", "close",
                                     "adj_close", "volume", "dividend"])
    df = df[df.week_date >= START].drop_duplicates(["ticker", "week_date"], keep="last")
    write_silver("prices_weekly", df)


def fred() -> None:
    meta = seed("fred_series").set_index("series_id")
    rows = [(sid, o["date"], float(o["value"]))
            for sid, path in latest_bronze("fred/observations").items()
            for o in get_json(path)["observations"] if o["value"] != "."]  # "." = missing in FRED
    df = pd.DataFrame(rows, columns=["series_id", "obs_date", "value"])
    df["obs_date"] = pd.to_datetime(df.obs_date)
    # Daily series -> last value of each month, dated to month start like FRED's monthly series.
    df["month"] = df.obs_date.dt.to_period("M").dt.to_timestamp()
    is_daily = df.series_id.map(meta.frequency).eq("D")
    daily = df[is_daily].sort_values("obs_date").groupby(["series_id", "month"], as_index=False).last()
    daily["obs_date"] = daily.month
    df = pd.concat([df[~is_daily], daily])[["series_id", "obs_date", "value"]]
    df["obs_date"] = df.obs_date.dt.date
    write_silver("fred_observations", df)
    write_silver("fred_series", seed("fred_series"))


def _iso(ts: str | None) -> date | None:
    return date.fromisoformat(ts[:10]) if ts else None


def sec() -> None:
    # Company attributes: one row per Bronze load (all loads kept) -> SCD2 in Gold.
    classes = {d: {r["ticker"]: r["sub_industry"] for r in get_json(p)}
               for d, _, p in bronze_files("sec/classification")}
    snaps, former = [], []
    for load_date, ticker, path in bronze_files("sec/submissions"):
        s = get_json(path)
        cik = int(s["cik"])
        snaps.append(dict(cik=cik, ticker=ticker, name=s["name"], sic=s.get("sic"),
                          sic_description=s.get("sicDescription"),
                          exchange=dict(zip(s.get("tickers", []), s.get("exchanges", []))).get(ticker),
                          fiscal_year_end=s.get("fiscalYearEnd"),
                          sub_industry=classes.get(load_date, {}).get(ticker),
                          load_date=date.fromisoformat(load_date)))
        former += [dict(cik=cik, name=f["name"], valid_from=_iso(f.get("from")), valid_to=_iso(f.get("to")))
                   for f in s.get("formerNames", [])]
    write_silver("sec_company", pd.DataFrame(snaps))
    write_silver("sec_former_names", pd.DataFrame(former, columns=["cik", "name", "valid_from", "valid_to"])
                 .drop_duplicates())

    # XBRL facts: every filing version kept (restatements visible in Silver).
    tag_map = {r.tag: (r.metric, r.priority) for r in seed("xbrl_tag_map").itertuples()}
    rows = []
    for ticker, path in latest_bronze("sec/companyfacts").items():
        cf = get_json(path)
        for tag, body in cf["facts"].get("us-gaap", {}).items():
            if tag not in tag_map:
                continue
            metric, priority = tag_map[tag]
            for f in body["units"].get("USD", []):
                if f.get("form") in SEC_FORMS and f["end"] >= "2013-01-01":
                    rows.append((int(cf["cik"]), ticker, metric, tag, priority, _iso(f.get("start")),
                                 _iso(f["end"]), float(f["val"]), f["form"], _iso(f["filed"]), f["accn"]))
    facts = pd.DataFrame(rows, columns=["cik", "ticker", "metric", "tag", "priority", "start", "end",
                                        "val", "form", "filed", "accn"])
    write_silver("sec_facts", facts)
    tags = seed("xbrl_tag_map")
    write_silver("sec_quarterly", derive_quarters(facts, set(tags[tags.kind == "flow"].metric),
                                                  set(tags[tags.kind == "instant"].metric)))


def derive_quarters(facts: pd.DataFrame, flow: set[str], instant: set[str]) -> pd.DataFrame:
    """Discrete fiscal quarters from raw XBRL facts.

    - Restatements: per period, the best-priority tag and its latest filed value win, but
      first_filed (the lookahead-safe join date) is the earliest filing of that period.
    - YTD de-cumulation: Qk = YTD(k) - YTD(k-1) when no direct 3-month value exists.
    - Q4 (no 10-Q exists): FY - 9M YTD, or FY - (Q1+Q2+Q3).
    """
    keys = ["cik", "metric", "start", "end"]
    # Tag choice per period: the company's best-covered tag first (so one series doesn't flip
    # between e.g. total and non-current debt), seed priority breaks ties and fills gaps.
    coverage = facts.groupby(["cik", "metric", "tag"]).end.transform("nunique")
    facts = facts.assign(rank=facts.priority - 1000 * coverage)
    f = facts[facts["rank"] == facts.groupby(keys, dropna=False)["rank"].transform("min")]
    f = f.sort_values("filed")
    v = f.groupby(keys, dropna=False).agg(
        value=("val", "last"), first_filed=("filed", "min"), last_filed=("filed", "max"),
        n_values=("val", "nunique")).reset_index()
    v["is_restated"] = v.n_values > 1

    inst = {(r.cik, r.metric, r.end): r for r in v[v.start.isna()].itertuples()}
    dur = v[v.start.notna()].copy()
    dur["days"] = [(e - s).days for s, e in zip(dur.start, dur.end)]
    period = {(r.cik, r.metric, r.start, r.end): r for r in dur.itertuples()}
    quarter = {(r.cik, r.metric, r.end): r for r in dur[dur.days.between(80, 100)].itertuples()}

    # Fiscal years = ~12-month periods of flow metrics; most common start per (cik, end).
    fy = dur[dur.metric.isin(flow) & dur.days.between(350, 380)]
    fy = fy.groupby(["cik", "end"]).start.agg(lambda s: s.mode()[0]).reset_index()
    years = [(cik, start, end) for cik, end, start in fy[["cik", "end", "start"]].itertuples(index=False)]
    # Fiscal year in progress (10-Qs filed, no 10-K yet): starts the day after the last 10-K year.
    years += [(cik, end + timedelta(days=1), None) for cik, end in fy.groupby("cik").end.max().items()]

    out = []
    for cik, fy_start, fy_end in years:
        upper = fy_end or fy_start + timedelta(days=380)
        within = dur[(dur.cik == cik) & (dur.end > fy_start) & (dur.end < upper) & (
            ((dur.start == fy_start) & dur.days.between(80, 290)) |
            ((dur.start >= fy_start) & dur.days.between(80, 100)))]
        ends = sorted(set(within.end))
        if fy_end:
            if len(ends) != 3:
                continue  # ponytail: odd fiscal years (transition periods) are skipped, not guessed
            ends.append(fy_end)
        elif not ends or len(ends) > 3:
            continue
        label_end = fy_end or fy_start + timedelta(days=364)
        fiscal_year = label_end.year - (label_end.month == 1 and label_end.day <= 7)
        bounds = [(fy_start if k == 0 else ends[k - 1] + timedelta(days=1), ends[k]) for k in range(len(ends))]

        def emit(metric, k, value, parts, method):
            q_start, q_end = bounds[k - 1]
            out.append(dict(cik=cik, metric=metric, fiscal_year=fiscal_year, fiscal_quarter=k,
                            period_start=q_start, period_end=q_end, value=value,
                            first_filed=max(p.first_filed for p in parts),
                            last_filed=max(p.last_filed for p in parts),
                            is_restated=any(p.is_restated for p in parts), method=method))

        for m in flow:
            got = {}
            for k, (_, q_end) in enumerate(bounds, 1):
                direct = quarter.get((cik, m, q_end))
                ytd = period.get((cik, m, fy_start, q_end))
                prev_ytd = period.get((cik, m, fy_start, ends[k - 2])) if k > 1 else None
                if direct is not None:
                    got[k] = (direct.value, [direct], "direct")
                elif ytd is not None and prev_ytd is not None:
                    got[k] = (ytd.value - prev_ytd.value, [ytd, prev_ytd], "ytd_diff")
                elif k == 4 and ytd is not None and all(j in got for j in (1, 2, 3)):
                    got[k] = (ytd.value - sum(got[j][0] for j in (1, 2, 3)),
                              [ytd] + [p for j in (1, 2, 3) for p in got[j][1]], "fy_minus_quarters")
                else:
                    continue
                emit(m, k, *got[k])
        for m in instant:
            for k, (_, q_end) in enumerate(bounds, 1):
                if (r := inst.get((cik, m, q_end))) is not None:
                    emit(m, k, r.value, [r], "instant")

    return pd.DataFrame(out, columns=["cik", "metric", "fiscal_year", "fiscal_quarter", "period_start",
                                      "period_end", "value", "first_filed", "last_filed", "is_restated",
                                      "method"])
