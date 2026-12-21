# Multistep Scientific Data Analysis — Skill v4

A one-command, independently verified workflow for scientific tables and SQLite:
case/source understanding → field mapping → recorded cleaning → assumption-driven
inference → figures → task-oriented report → contract coverage → delivery manifest.

## Architecture

| File | Responsibility |
|---|---|
| `SKILL.md` | Agent operating rules, statistical decisions and completion criteria. |
| `case_runner.py` | Source selection, explicit-argument precedence, orchestration and final manifest. |
| `analyze.py` | Deterministic import, schema inference, cleaning, statistics and figure metadata. |
| `reporting.py` | Executive summary, result tables and deterministic report rendering. |
| `verify_output.py` | Independent numerical, contract, evidence, figure and full-report verification. |
| `EXAMPLE.md` | Clearly labelled synthetic interface example. |

Only UTF-8 text resources are submitted. Case answers, CSVs, PNGs and result evidence are
computed at runtime under `/app/output/`; no official case output is bundled.

## Dependencies

Python 3, NumPy, pandas, SciPy, Matplotlib and standard-library `sqlite3`, available in the
challenge scientific-python runtime. XLS(X) additionally requires a pandas Excel engine
such as `python-calamine`. Without an engine, the runner may use only a unique
structure-matching official sibling CSV/SQLite snapshot and must log that source change.
No network access or author-local path is required. Tested locally with Python 3.12.14,
NumPy 2.5.3, pandas 3.1.2, SciPy 1.18.1 and Matplotlib 3.11.2.

## Standard call

```bash
python /skills/weekly-skill/case_runner.py
```

Defaults:

- case: `/input/case.json`
- task: `/input/task.md`
- work: `/app/work`
- output: `/app/output`

The command performs analysis **and** independent verification. It returns zero only for a
complete delivery; failed, blocked and incomplete cases retain structured artifacts and a
manifest. A contract-shaped partial result is written early to limit timeout losses.

## Explicit overrides

```bash
python /skills/weekly-skill/case_runner.py \
  --case /input/case.json --task /input/task.md \
  --data /input/data.csv --group class_col --target outcome_col \
  --work /app/work --out /app/output
```

- `--data PATH`: explicit input takes precedence; an invalid explicit path never falls back
  to another file. Without it, the runner uses the case source or a uniquely identified
  task-matching input and records the rationale.
- `--no-header --names a,b,c`: explicit header handling for text tables. Known UCI-style
  headerless structures can also be inferred from actual shape plus source/task semantics.
- `--table NAME` / `--query SQL`: explicit CLI settings override case database settings.
  A CLI table suppresses a case-level query. Ambiguous multi-table/multi-source inputs fail.
- `--group` / `--target` / `--numeric`: explicit fields override inference and are never
  silently substituted. Numeric class codes remain groups, not continuous predictors.
- `--missing keep|listwise`: default per-analysis complete cases; optional whole-table deletion.
- `--drop-duplicates`: opt-in deletion; default identifies, counts and retains duplicates.
- `--no-plot`: diagnostic use only when figures are not required by the contract.

## Outputs

- `result.json`: front-loaded so summary, key findings, conclusions, limitations and contract
  answers precede bulky evidence; exact case id, computed summary, status fields, analysis
  plan, data profile, cleaning, statistical results, conclusions, evidence, uncertainty,
  change records, verification and every original contract field mirrored at root.
- `case_review.md`: written by the agent after reviewing the run, explaining source choice,
  field mapping, cleaning decisions with counts, assumption-based test choices, contract
  answers and limitations for the specific case.
- `report.md`: executive summary, cleaning impact, overall/per-group descriptive tables,
  method and assumption audits, raw/BH p-values, effect sizes, significant post-hoc pairs,
  target associations, regression coefficients/intervals, figures and contract coverage.
- `analysis_plan.json`, `data_dictionary.json`, `source_selection.json`,
  `contract_coverage.json`: field roles, units when established, source rationale and
  field-level answer coverage.
- `raw_snapshot.csv`, `cleaned_data.csv`, `outlier_flags.csv` when applicable,
  `cleaning_rules.json`, `statistics.json`, `profile.json`, `provenance.json`.
- `query.sql` for SQLite, `figures/*.png`, and exact executable copies.
- `validation.json`: independent verification checks and failures.
- `delivery_manifest.json`: final status, source selection, return codes, and each delivered
  file's size and SHA-256.

Repeated runs invalidate only pipeline-owned artifacts, preventing stale figures or query
files from entering a new manifest. Unrelated files in the output directory are preserved.

## Statistical contract

- Two groups: Student t, Welch t or Mann–Whitney U according to Shapiro–Wilk and
  median-centred Levene, with Cohen's d or rank-biserial effect.
- Three or more groups: ordinary ANOVA/Tukey/η² when justified; actual Welch ANOVA with
  Welch df and Games–Howell (or documented Welch–Holm fallback); Kruskal–Wallis with
  pairwise Mann–Whitney/Holm and ε² for non-normal or not-assessable distributions.
- BH correction across omnibus variables and within correlation families; adjusted pairwise
  inference within each variable. Conclusions follow adjusted significance.
- Pairwise-complete Pearson/Spearman associations; complete-case OLS with coefficients,
  intervals, R²/adjusted R², residual diagnostics, matrix rank and condition number.
- Undefined tests are `not_applicable`. Machine-zero p-values are explicitly marked
  `p_underflow` and represented at the floating-point lower bound, never claimed as exact
  scientific p=0.

## Verification scope

`verify_output.py` independently checks:

1. strict JSON, exact case id, recursively non-empty contract answers and exact root mirrors;
2. raw snapshot/profile/dataset dimensions, names, duplicate and cleaning counts;
3. recomputed descriptive/group statistics, correlations and OLS R² from saved CSVs;
4. analysis plan, data dictionary, source-selection and contract-coverage artifacts;
5. PNG signatures, SHA-256, byte counts, input rows, and plotted n/group/category counts;
6. deterministic equality of the entire pre-validation report with the structured result;
7. pipeline checks and validation-dependent contract values after verification.

Tampering with a mean, regression coefficient, interval, duplicate count, report p-value,
figure or root/contract mirror remains a failure on repeated verification. After a legitimate
manual result edit, run `reporting.py --out /app/output` and then the verifier.

## Boundaries

Designed for independent observations in numeric/categorical tables. It does not provide
causal identification, repeated-measures/mixed models, survival/time-series/Bayesian models,
image/audio/sequence analysis or automated domain recommendations. OLS R² is in-sample
association, not out-of-sample performance. Use a justified domain-specific model when the
design requires one while retaining the source and evidence discipline.
