#!/usr/bin/env bash
# Build main.pdf (run twice so the table of contents and page references resolve).
set -euo pipefail
cd "$(dirname "$0")"
pdflatex -interaction=nonstopmode -halt-on-error main.tex >/dev/null
pdflatex -interaction=nonstopmode -halt-on-error main.tex >/dev/null
echo "built report/main.pdf"
