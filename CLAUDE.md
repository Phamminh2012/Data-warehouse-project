# Project notes

S&P 500 Tech Investment DSS (CO4031 Data Warehouse & DSS course project). See README.md for the stack and commands.

- Course framing (problem definition, semistructured, tactical models, compound DSS): docs/dss_analysis.md
- Data catalog: docs/data_catalog.md
- Never run extract steps while testing: Alpha Vantage allows 25 calls/day. Check with `python -m pipeline.run dq-<group>` instead.
- No `;` inside SQL comments in sql/gold (statements are split on `;`).
- Commit messages: no Claude co-author or attribution lines.
