from datetime import date as d

import pandas as pd

from pipeline.silver import derive_quarters

COLS = ["cik", "metric", "tag", "priority", "start", "end", "val", "filed"]


def fact(metric, start, end, val, filed, priority=1):
    return (1, metric, f"{metric}_tag{priority}", priority, start, end, val, filed)


def test_ytd_q4_restatement_and_tag_fallback():
    facts = pd.DataFrame([
        # Revenue: Q1 direct, Q2/Q3 only as YTD (like cash flow), Q4 only via the 10-K.
        fact("revenue", d(2023, 1, 1), d(2023, 3, 31), 100, d(2023, 5, 1)),
        fact("revenue", d(2023, 1, 1), d(2023, 6, 30), 250, d(2023, 8, 1)),
        fact("revenue", d(2023, 1, 1), d(2023, 9, 30), 420, d(2023, 11, 1)),
        fact("revenue", d(2023, 1, 1), d(2023, 12, 31), 600, d(2024, 2, 1)),
        # Restated FY in a later 10-K: latest value wins, first filing date kept.
        fact("revenue", d(2023, 1, 1), d(2023, 12, 31), 610, d(2025, 2, 1)),
        # A lower-priority tag for the same period must be ignored.
        fact("revenue", d(2023, 1, 1), d(2023, 3, 31), 999, d(2023, 5, 1), priority=2),
        # Balance sheet instant at Q2 end.
        fact("total_assets", None, d(2023, 6, 30), 5000, d(2023, 8, 1)),
    ], columns=COLS)

    q = derive_quarters(facts, {"revenue"}, {"total_assets"})
    rev = q[q.metric == "revenue"].set_index("fiscal_quarter")

    assert rev.value.to_dict() == {1: 100, 2: 150, 3: 170, 4: 190}
    assert list(rev.method) == ["direct", "ytd_diff", "ytd_diff", "ytd_diff"]
    assert rev.loc[4, "first_filed"] == d(2024, 2, 1)   # lookahead-safe date = original 10-K
    assert rev.loc[4, "last_filed"] == d(2025, 2, 1)
    assert rev.loc[4, "is_restated"] and not rev.loc[1, "is_restated"]
    assert rev.loc[2, "period_start"] == d(2023, 4, 1)
    assert set(rev.fiscal_year) == {2023}

    assets = q[q.metric == "total_assets"]
    assert assets[["fiscal_quarter", "value"]].values.tolist() == [[2, 5000]]


def test_q4_from_fy_minus_quarters_and_fiscal_year_label():
    # NVDA-style fiscal year ending late January; only discrete quarters + FY reported.
    q_ends = [d(2023, 4, 30), d(2023, 7, 30), d(2023, 10, 29)]
    starts = [d(2023, 1, 30), d(2023, 5, 1), d(2023, 7, 31)]
    facts = pd.DataFrame(
        [fact("revenue", s, e, 10 * (i + 1), e) for i, (s, e) in enumerate(zip(starts, q_ends))]
        + [fact("revenue", d(2023, 1, 30), d(2024, 1, 28), 100, d(2024, 2, 21))], columns=COLS)
    q = derive_quarters(facts, {"revenue"}, set()).set_index("fiscal_quarter")
    assert q.loc[4, "value"] == 100 - 60
    assert q.loc[4, "method"] == "fy_minus_quarters"
    assert set(q.fiscal_year) == {2024}


def test_fiscal_year_in_progress_is_emitted():
    # FY2023 closed by a 10-K; FY2024 has only Q1 + H1 YTD filed so far (no 10-K yet).
    facts = pd.DataFrame([
        fact("revenue", d(2023, 1, 1), d(2023, 3, 31), 100, d(2023, 5, 1)),
        fact("revenue", d(2023, 1, 1), d(2023, 6, 30), 250, d(2023, 8, 1)),
        fact("revenue", d(2023, 1, 1), d(2023, 9, 30), 420, d(2023, 11, 1)),
        fact("revenue", d(2023, 1, 1), d(2023, 12, 31), 600, d(2024, 2, 1)),
        fact("revenue", d(2024, 1, 1), d(2024, 3, 31), 130, d(2024, 5, 1)),
        fact("revenue", d(2024, 1, 1), d(2024, 6, 30), 270, d(2024, 8, 1)),
    ], columns=COLS)
    q = derive_quarters(facts, {"revenue"}, set())
    open_year = q[q.fiscal_year == 2024].set_index("fiscal_quarter")
    assert open_year.value.to_dict() == {1: 130, 2: 140}
    assert open_year.loc[2, "first_filed"] == d(2024, 8, 1)
    assert len(q[q.fiscal_year == 2023]) == 4
