# Multistep Scientific Data Analysis — Skill

A reusable Skill that turns a raw scientific table into a **recomputable** analysis:
import → field/type alignment → rule-recorded cleaning → assumption-driven inference →
visualisation → report with backfilled numbers → independently validated `result.json`.

## What it solves

A plausible figure can still contain a wrong number when a header row is consumed, a
column is silently coerced, an empty group is mislabelled, or a test's assumptions are
ignored. This Skill makes those failures visible and prevents unsupported completion:

- raw and cleaned snapshots, input/code hashes and software versions are retained;
- every row deletion or cell conversion has a recorded rule and count;
- every test carries n, method, assumptions, statistic, raw/adjusted p and effect size;
- undefined tests are `not_applicable`, never converted to “not significant”;
- `verify_output.py` recomputes results from the saved artifacts, not pipeline memory.

## Files

| File | Role |
|---|---|
| `SKILL.md` | Agent workflow, statistical decision rules, validation and failure handling. |
| `analyze.py` | Deterministic import, cleaning, statistics, figures and reporting pipeline. |
| `verify_output.py` | Independent strict-JSON, schema, file and numerical recomputation checks. |
| `EXAMPLE.md` | Minimal illustrative call and output, explicitly not an official case result. |

Only UTF-8 text resources are submitted. CSVs, figures and JSON evidence are produced at
runtime under `/app/output/`.

## Dependencies

Python 3, NumPy, pandas, SciPy, Matplotlib and standard-library `sqlite3`. These are in
the challenge's scientific-python runtime. XLS(X) additionally requires a pandas Excel
engine such as `python-calamine`; without one, select an official CSV/SQLite snapshot
explicitly and record that source change rather than silently substituting a file. No network access or author-local file is
needed. The implementation was tested with Python 3.12.14, NumPy 2.5.3, pandas 3.1.2,
SciPy 1.18.1 and Matplotlib 3.11.2; version-dependent APIs have documented fallbacks.

## Call

```bash
python /skills/weekly-skill/analyze.py \
  --case /input/case.json --task /input/task.md \
  --work /app/work --out /app/output \
  [--data /input/data.csv] [--no-header --names col1,col2,...] \
  [--table t | --query "SELECT ..."] \
  [--group class_col] [--target outcome_col] [--alpha 0.05]

python /skills/weekly-skill/verify_output.py \
  --out /app/output --case /input/case.json
```

Key options:

- `--data PATH`: CSV/TSV/XLS(X)/SQLite file, embedded case data, or an unambiguous data
  directory. Headerless UCI-style numeric-first files are detected and warned about;
  confirm names against the case data dictionary rather than relying on generated names.
- `--table` / `--query`: select a database table/query. Ambiguous multi-table input fails
  honestly instead of selecting the alphabetically first table.
- `--group` / `--target`: explicit analysis fields. Missing explicit fields return
  `blocked`; no silent substitution. Numeric group codes are excluded from continuous
  correlations and regression features.
- `--missing keep|listwise`: default `keep` uses per-analysis complete cases. `listwise`
  deletes whole-table incomplete rows only when explicitly requested.
- `--drop-duplicates`: remove exact duplicates; default identifies, counts and retains.
- `--no-plot`: disable figures for a quick diagnostic run; the final case should normally
  include figures. Independent validation respects the recorded setting.

## Outputs

- `result.json`: `case_id`, separate pipeline/case status, analysis plan, data profile,
  cleaning rules, descriptive/group/correlation/regression results, factual conclusions,
  uncertainty, change records, evidence, verification and all original contract fields.
- `report.md`: generated from the same computed values, with methods, assumptions,
  corrections, coefficients, figure links and independent-validation outcome.
- `raw_snapshot.csv`, `cleaned_data.csv`, `outlier_flags.csv` when applicable.
- `profile.json`, `cleaning_rules.json`, `statistics.json`, `provenance.json`.
- `validation.json`: independent recomputation outcome; any failure forces `partial`.
- `analyze.py`, `verify_output.py`: exact executable copies used for the case.
- `figures/*.png`: per-variable labelled group boxplots with raw points, histograms,
  target scatterplots with descriptive OLS lines, and observed count bars.

## Statistical rules

- **Two groups:** Shapiro–Wilk and median-centred Levene guide Student t, Welch t or
  Mann–Whitney U; report Cohen's d or rank-biserial effect as appropriate.
- **Three or more groups:** ordinary ANOVA + Tukey HSD + η² when assumptions hold;
  otherwise an actual Welch ANOVA with Welch degrees of freedom + Games–Howell (or a
  documented Welch–Holm fallback). Non-normal data use Kruskal–Wallis + pairwise
  Mann–Whitney/Holm + ε². Different effect-size definitions are not ranked together.
- **Multiplicity:** Holm/Tukey/Games–Howell within a variable; Benjamini–Hochberg across
  omnibus variable tests and within correlation families. Raw and adjusted p-values are
  retained at full finite precision.
- **Regression:** complete-case OLS with coefficients, 95% intervals, R²/adjusted R²,
  residual checks, rank and condition number. Constant features are recorded and dropped;
  rank-deficient or non-positive residual-df models are not reported as full solutions.
- **Cleaning:** blank strings become recorded missing values. Tukey-IQR outliers include
  source row indices and remain in the data, including the zero-IQR case.

## Boundaries

This Skill handles independent observations in numeric/categorical tables. It does not
implement causal identification, repeated measures/mixed effects, survival, time-series,
Bayesian models, image/audio/sequence analysis, or automated causal language. OLS R² is
in-sample association, not out-of-sample predictive performance. Domain-specific tasks
require an explicitly justified replacement model while retaining the evidence workflow.

## Self-check

`verify_output.py` must return zero. It checks strict JSON, required fields, exact
contract/root equality, raw/cleaned row counts, independently recomputed descriptive and
group statistics, Pearson correlations, OLS R², evidence paths and real figure files.
An unmapped contract field or any failed check remains `partial`; it must be resolved
against the case task rather than hidden by generic prose.
