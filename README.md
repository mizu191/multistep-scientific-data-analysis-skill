# Multistep Scientific Data Analysis — Skill

A reusable Skill that turns a raw scientific table into a **recomputable** analysis:
import → field/type alignment → cleaning (with recorded rules) → assumption-checked
statistics → chart selection → report with numbers backfilled → `result.json` that
mirrors the case's `output_contract`.

## What it solves

Researchers hand agents a raw table plus a one-line request ("handle the missing
values and duplicates, tell me whether the groups differ, draw the right figure,
give me a slide-ready summary"). Naive agents often return a plausible figure with a
wrong number, silently drop rows, or give a conclusion with no way to recompute it.
This skill fixes those failures by making **every step explicit and traceable**:

- every dropped/changed row is recorded with a rule and before/after counts;
- every statistic carries the method, assumption checks, p-value and effect size;
- every number in the report is backfilled from computed results, not retyped;
- failures are reported honestly, never masked.

## Files

| File | Role |
|---|---|
| `SKILL.md` | The skill instructions (workflow, statistics decision tree, validation, failure modes). |
| `analyze.py` | Deterministic pipeline (Python 3, `numpy`/`pandas`/`matplotlib`/`scipy`). |

No non-text resources are required at authoring time. Figures, cleaned CSVs and JSON
evidence are produced at **runtime** under `/app/output/`.

## Dependencies

- Python ≥ 3.9
- `numpy`, `pandas`, `matplotlib`, `scipy` (all present in the "scientific-python"
  runtime listed by the challenge).
- `sqlite3` from the Python standard library for `.db` inputs.

No extra installation is needed inside the evaluation runtime.

## How to run

```bash
python analyze.py \
  --case /input/case.json --task /input/task.md \
  --work /app/work --out /app/output \
  [--data /input/data.csv] [--no-header --names col1,col2,...] \
  [--table t | --query "SELECT ..."] \
  [--group class_col] [--target outcome_col] [--alpha 0.05]
```

Key flags:

- `--data PATH` — CSV/TSV/XLS(X)/SQLite file or a directory to scan. If omitted the
  script tries to find the source inside `case.json` (`data_path`, `dataset`, `file`,
  `csv`, `database`, embedded `records`/`rows`/`data`).
- `--no-header --names a,b,c` — for header-less CSVs (e.g. classic UCI `.data` files).
- `--table NAME` / `--query SQL` — for SQLite databases.
- `--group COL` — categorical group for comparisons (auto-detected otherwise).
- `--target COL` — continuous outcome for correlation/regression.
- `--drop-duplicates` — remove exact-duplicate rows (default keeps and reports them).
- `--alpha 0.05` — significance level.

## Output (under `--out`)

- `result.json` — graded result with `case_id`, `status`, `pipeline_status`,
  `case_status`, `data_profile`, `cleaning`, `analysis` (descriptive / group_comparison
  / correlations / regression), auto-generated `conclusions`, `evidence`,
  `uncertainty`, `change_records`, `verification`, and a fully filled `output_contract`.
- `report.md` — numbers backfilled from `statistics.json`.
- `cleaned_data.csv`, `profile.json`, `cleaning_rules.json`, `statistics.json` — evidence.
- `figures/*.png` — charts.

## Method notes (what "correct" means here)

- **Cleaning.** Missing values are reported; listwise deletion is applied only under
  the documented rule. Exact duplicates are *identified, counted and retained* so that
  statistics stay on the full input snapshot (pass `--drop-duplicates` to remove them
  with a recorded rule). Outliers are flagged by the Tukey IQR (1.5×) rule and **kept**
  unless the case explicitly requires removal, which is then justified and recorded.
- **Statistics.** Method is chosen from assumptions, not habit:
  - k≥3 groups, normal + equal variance → one-way ANOVA + Tukey HSD + η²;
  - normal + unequal variance → Welch ANOVA (+ note) + Bonferroni post-hoc;
  - non-normal → Kruskal–Wallis + Bonferroni pairwise + ε²;
  - 2 groups → Student/Welch t or Mann–Whitney U + Cohen's d;
  - association → Pearson r + Spearman ρ, and OLS regression with R² + residual check.
- **Multiple comparisons** are corrected in all post-hoc tests.
- **Charts.** boxplot for group comparison, histogram for distribution, scatter for
  two continuous variables, bar chart for counts.

## Boundaries / when NOT to use

- Not for image, audio, genomic-sequence, or free-text inputs (it expects tabular
  numeric/categorical data).
- Not a substitute for domain-specific models (e.g. survival, mixed-effects,
  time-series, Bayesian inference); for those, use this skill's import/cleaning/evidence
  stages and swap in the appropriate model explicitly.
- Assumes independence of observations; correlated/repeated measures require a
  different test that must be stated by the caller.

## Self-check

Run the script, then verify in `result.json`: (1) `case_id` matches the case; (2) all
`output_contract` keys are non-null at root and under `output_contract`; (3) cleaning
before/after counts are consistent; (4) every group comparison has method + statistic
+ p + effect size + assumption checks; (5) `report.md` numbers equal `result.json`.
