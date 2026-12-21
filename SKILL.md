---
name: multistep-scientific-data-analysis
description: End-to-end reproducible analysis for /input/case.json and task.md using tables or SQLite. Use when a case requires field alignment, recorded cleaning, assumption-checked group tests, correlation/OLS, figures, database evidence, and a result.json that answers every output_contract field with independently verified artifacts. Not for causal identification, repeated measures, or domain-specific models requiring a different design.
---

# Multistep Scientific Data Analysis

## Required execution model

Read `/input/case.json` and `/input/task.md` first, then use the single-command runner:

```bash
python /skills/weekly-skill/case_runner.py
```

Default paths are `/input/case.json`, `/input/task.md`, `/app/work` and `/app/output`.
The runner writes a contract-shaped partial result early, selects the evidenced source,
infers an analysis plan, runs `analyze.py`, renders `reporting.py`, invokes
`verify_output.py`, and writes `delivery_manifest.json`. Do not stop after `analyze.py`:
only the runner's completed verification establishes the final delivery status.

Use explicit flags only when the case requires them; they always override inference:

```bash
python /skills/weekly-skill/case_runner.py \
  [--data /input/data.csv] [--no-header --names col1,col2,...] \
  [--table measurements | --query "SELECT ..."] \
  [--group class_col] [--target outcome_col] [--numeric c1,c2,c3] \
  [--missing keep|listwise] [--drop-duplicates] [--alpha 0.05]
```

An explicit invalid `--data` path fails; it is never replaced by another input. CLI
`--query` takes precedence over case query settings. CLI `--table` without `--query`
suppresses a case-level query. Ambiguous sources fail rather than selecting the first
file. A missing Excel engine permits only a unique structure-matching official sibling
CSV/SQLite fallback, which is logged in `source_selection.json` and `change_records`.

## Case review before accepting output

1. **Contract and task.** Extract the exact `case_id`, every original `output_contract`
   key, requested outcomes, target/group fields, cleaning policy, database request and
   required figures. Nested contracts are supported.
2. **Source and field plan.** Inspect `source_selection.json`, `analysis_plan.json` and
   `data_dictionary.json`. Confirm the selected input, source-to-analysis column mapping,
   roles, units and task requirements. Known UCI-style schemas are recognised only when
   table structure and source/task semantics agree; generic `species` data are not
   automatically relabelled as Iris. No statistical answers are stored in the Skill.
3. **Contract coverage.** Inspect `contract_coverage.json` and the `contract_mapping`
   report table. Empty containers, `not_computed`, and `unmapped` are not answers.
   Descriptive contracts include overall and per-group statistics when groups exist;
   row-count and group-count contracts use the declared raw or cleaned population.
4. **Scientific interpretation.** Check that the report answers the actual question,
   including direction, group means, effect sizes, adjusted significance and applicable
   post-hoc pairs. Do not replace computed results with generic narrative.

If a legitimate manual correction is necessary, preserve every original contract key and
its root mirror, record the edit in `change_records`, then rebuild and reverify:

```bash
python /skills/weekly-skill/reporting.py --out /app/output
python /skills/weekly-skill/verify_output.py --out /app/output --case /input/case.json
```

## Cleaning contract

- **Missing values:** default `keep`; each outcome/group, correlation pair and regression
  model uses its own recorded complete cases. Use `--missing listwise` only when requested.
- **Duplicates:** identify and count exact duplicates; retain by default. Remove only with
  an explicit `--drop-duplicates` instruction and record before/after counts.
- **Outliers:** flag Tukey-IQR (1.5×) observations with source row indices and retain them,
  including the zero-IQR case. Never silently delete or impute observations.
- **Provenance:** preserve the parsed source before numeric coercion, the exact input hash,
  executed SQL, cleaning rules, field conversions, parameters and software versions.
- **Repeated runs:** the runner invalidates only pipeline-owned old artifacts. Unrelated
  user files are preserved; stale PNGs, queries and manifests cannot enter a new delivery.

## Statistical decision rules

For every numeric outcome, report n, method, assumptions, statistic, raw and adjusted p,
effect size and alpha. Undefined tests are `not_applicable`, not negative findings.

- **Two groups:** Shapiro–Wilk and median-centred Levene guide Student t, Welch t or
  Mann–Whitney U, with Cohen's d or rank-biserial effect as appropriate.
- **Three or more groups:** ordinary ANOVA + Tukey HSD + η² when normality and variance
  assumptions hold. Otherwise use an actual Welch ANOVA with Welch degrees of freedom +
  Games–Howell, or the documented Welch–Holm fallback. Non-normal/not-assessable data use
  Kruskal–Wallis + pairwise Mann–Whitney/Holm + ε².
- **Multiplicity:** adjust pairwise tests within each variable; apply Benjamini–Hochberg
  across omnibus variable tests and within correlation families. Conclusions use adjusted
  significance. Do not rank unlike effect sizes across test families.
- **Association:** pairwise-complete Pearson r and Spearman ρ, retaining n and adjusted p.
- **OLS:** complete cases, coefficients, 95% intervals, R²/adjusted R², residual checks,
  matrix rank and condition number. Constant/collinear features and non-positive residual
  degrees of freedom are explicit limitations. R² is in-sample association, not predictive
  validation or causal identification.
- **Numerical underflow:** a machine-zero p-value is stored at the floating-point lower
  bound with `p_underflow: true`; it is not an exact p=0 claim. Reports label the underflow.

Observations are assumed independent by design. A table alone cannot establish independence
or exclude clustered/repeated-measure dependence; state this limitation where consequential.

## Figures

Use boxplots with raw points for group distributions, histograms for distributions,
scatterplots with descriptive OLS lines for target/predictor pairs, and observed-count bars
without invented error bars. Figure paths are portable relative paths. PNG signatures,
file hashes, byte counts, input row counts and plotted n/group counts are independently
checked. If any requested figure fails, the case cannot be `complete`.

## Required result and evidence

`/app/output/result.json` contains at least:

```json
{
  "case_id": "exact case id",
  "status": "complete|partial|failed|blocked",
  "pipeline_status": "complete|partial|failed|blocked",
  "case_status": "complete|incomplete",
  "summary": "computed key findings",
  "dataset": {},
  "data_profile": {},
  "analysis_plan": {},
  "cleaning": {"rules": [], "meta": {}},
  "analysis": {},
  "key_findings": {},
  "conclusions": [],
  "evidence": {},
  "uncertainty": [],
  "change_records": [],
  "verification": [],
  "output_contract": {}
}
```

Every original contract field must also occur at the result root and exactly mirror its
`output_contract` value. Supporting artifacts include `report.md`, raw/cleaned CSVs,
`statistics.json`, `analysis_plan.json`, `data_dictionary.json`, `source_selection.json`,
`contract_coverage.json`, `provenance.json`, `query.sql` when applicable, outlier flags,
PNG figures, executable copies, `validation.json` and `delivery_manifest.json`.

## Completion and failure handling

`complete` requires all of the following:

1. Exact case id and complete, recursively non-empty contract coverage with exact mirrors.
2. Dataset, raw snapshot, profile and cleaning dimensions/names/counts agree.
3. Saved descriptive statistics, group statistics, correlations and OLS R² are independently
   recomputed from the cleaned CSV.
4. Analysis plan, data dictionary, SQL and required evidence files agree with the result.
5. PNG hashes, sizes and plotted sample counts agree with the underlying cleaned data.
6. The entire pre-validation report deterministically matches the structured result; editing
   a mean, coefficient, interval, duplicate count or p-value causes failure.
7. Conclusions follow adjusted inference, limitations are recorded, and every pipeline check
   passes. A pre-existing root/contract mismatch is preserved and fails on every run.

Materially missing input, unknown explicit fields, unreadable databases, permission errors,
zero cleaned rows and ambiguous sources return honest `failed` or `blocked` results with
uncertainty and change records. A completed pipeline with validation drift becomes `partial`;
the verifier does not relabel an original failure as a generic partial success. Even on an
argument error, the runner attempts to leave a final result, validation record and manifest.

Stay within the case budget (~64 model requests, ~900 seconds, ≤16384 tokens per response).
One orchestrated run plus focused inspection is normally sufficient. Never invent benchmark
scores, whiteboards, software state, scientific data or precomputed case answers.
