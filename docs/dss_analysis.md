# The application in DSS course terms (CO4031, Turban 9e)

Page numbers are the printed pages of Turban, Aronson & Liang, *Decision Support and Business Intelligence Systems*, 9th ed.

## 1. Problem analysis (Intelligence phase)

### Understand the domain and its environment
- **Decision maker:** the Portfolio Manager (PM) of an investment firm running S&P 500 portfolios for clients. The Investment Committee approves; equity analysts do the daily research (README.md).
- **Universe:** 20 tech companies in 4 sub-industries; QQQ and SPY are benchmarks (22 price tickers).
- **Environment:**
  - **Uncertainty:** future returns are unknown. The realized 3-month return is used only to evaluate, never as an input (docs/data_catalog.md, "Evaluation only").
  - **Many sources, different frequencies:** weekly prices, quarterly SEC filings (different fiscal calendars, restatements), macro series with release lags.
  - **Uncontrollable factors** (Turban p. 50): interest rates, inflation, the semiconductor cycle. That is why macro is shown as context next to the picks, not put into the score.
  - **Survivorship bias:** the 20 names were picked with today's knowledge.

### Identify the problem
- **Current:** the shortlist takes "days of manual spreadsheet work" (MINH_REVIEW.md). Implied by the goals: scoring is not consistent or explainable, and there is a risk of using data that was not public yet (lookahead).
- **Desired:** a consistent, explainable, point-in-time-correct shortlist in under an hour that beats QQQ/SPY.
- **Gap:** scattered raw data, no trustworthy as-of-date view, no way to test whether a selection rule adds value.

### Define the problem
- **Statement:** every quarter, choose which of the 20 stocks to hold (equal weight, 3 months) to beat QQQ/SPY, using only data public at the decision date, defensible to the Investment Committee.
- **Decision variables:** five pillar weights (0–100, step 5), N (3–10), max per sub-industry (1–5), excluded tickers, screener thresholds and sub-industry filter, as-of month, backtest start year.
- **Uncontrollable variables:** future prices, company results, macro conditions, benchmark returns.
- **Result variables:** composite score, rank, pillar contributions; annualised return, volatility, max drawdown, % of quarters beating QQQ; % of 500 random portfolios beating QQQ and beating the strategy.
- **Constraints:** fixed universe, long-only equal weight, sub-industry cap, entry at the first weekly close after quarter end, no costs or taxes, drawdown measured at quarter ends only.

## 2. Structured, semistructured or unstructured? Semistructured

Gorry & Scott Morton: semistructured = some, not all, of Simon's phases are structured.

| Phase | Structured? | Why |
|---|---|---|
| Intelligence | Largely structured | Automated pipeline, data quality checks, reports |
| Design | Partly | Alternatives and formula fixed; the weights are the PM's judgment |
| Choice | Judgmental, partly supported | App proposes a top-N; the PM and Committee decide |
| Implementation | Not supported | No order placement |

**Nine-cell framework:** cell 5, semistructured × management control.
- Expected objection: Figure 1.2 (p. 11) puts "Investment portfolio" in cell 3 (structured × strategic planning).
- Not structured: an investment strategy is structured only when the objectives are clearly defined (p. 12). Here the weights are judgment.
- Not strategic: management control is the efficient use of resources toward goals (Anthony, p. 13). Picking stocks each quarter inside a fixed tech mandate is management control. Setting the mandate itself would be strategic.

## 3. Managers at all levels, or individuals? Individuals at the middle level

- DSS characteristics #2 (all managerial levels) and #3 (individuals and groups) describe what a DSS *can* do (p. 78), not requirements.
- **Personal support:** the PM and the analysts.
- **Group support only in Turban's sense** (p. 83): separate but interrelated tasks. Turban: "not the same as a GSS". No collaboration features.
- **Not supported:** top management, clients, trading.
- **Institutional DSS** (p. 82): a recurring decision. Turban's example is a portfolio management system.

## 4. Business analytics

| Type | Answer | Where |
|---|---|---|
| Descriptive | Yes | Home (growth of $100, risk vs return), Compare (radar, restatement flag), Screener, Data Quality |
| Diagnostic | Partial | Backtest "Is it the scoring, or the universe?" and the exclude-ticker test; Shortlist "why each company made the list" |
| Predictive | No | No forecasting model. The score assumes high score → higher return; the backtest checks this on past data only |
| Prescriptive | Partial | Recommended top-N under a cap, what-if and sensitivity analysis; no optimization |
| Cognitive | No | Rule-based scoring, no AI |

## 5. Model management: Tactical

- Tactical models are "used mainly by middle managers to assist in allocating and controlling the organization's resources" (pp. 96–97). The PM reallocates capital every quarter inside a set mandate (1 month to 2 years horizon).
- Not strategic (one-off: M&A, plant location). Not operational (daily transactions).
- Caveat: Turban says tactical models mostly use internal data; this system uses only external data.
- In Turban's terms they are also **analytical models**: percentile scoring, weighted composite, backtest simulation.

## 6. AIS SIGDSS: Compound DSS (data-driven + model-driven)

| Component | Class |
|---|---|
| Lakehouse, star schema, Trino, descriptive pages | Data-driven |
| Weighted scoring with what-if and sensitivity, backtest and 500 random portfolios (simulation) | Model-driven |
| SEC data | Read as XBRL numbers, so not document-driven |
| Rules / expert system | None, so not knowledge-driven |
| Collaboration | None, so not communication-driven |

## Four DSS subsystems
- **Data management:** Airflow pipeline, Bronze/Silver/Gold Iceberg (snapshots, time travel), SCD2 `dim_company`, data quality checks with rollback, Marquez lineage (including data quality results).
- **Model management:** scoring (sql/gold/07, app/common.py), backtest and random portfolios (app/backtest.py), sensitivity (Shortlist page).
- **User interface:** Streamlit app.
- **Knowledge-based:** not present.

## Weak points to admit if asked
No support for implementation (characteristic #5, all phases), no predictive model, no collaboration features for the Committee.
