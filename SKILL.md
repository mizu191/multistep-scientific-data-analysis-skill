---
name: multistep-scientific-data-analysis
description: Reproducible multi-step scientific data analysis for a given case.json + task.md. Guides the agent through data import, field/type alignment, cleaning (missing, outliers, duplicates with recorded rules), assumption-checked statistics, chart selection, and a verifiable result.json that mirrors every output_contract field. Use whenever a case asks to analyse a table (CSV/SQLite) and return numbers, figures and evidence that can be recomputed.
---

# Multistep Scientific Data Analysis

Do not start computing until you have read the case contract. The single most
common failure is producing a correct-looking figure with a wrong number because
one column was mis-typed, one row was silently dropped, or one test's assumptions
were ignored. This skill makes every step explicit and recomputable.

## Golden rules (non-negotiable)

1. **Read the output contract first.** Open `/input/case.json` and `/input/task.md`,
   and copy out the exact `output_contract` field names, the required files, and the
   exact `case_id`. The final `result.json` MUST contain `case_id` and every
   `output_contract` field with a real value (not `null`), mirrored both at the root
   and under an `output_contract` object.
2. **Never silently drop data.** Every deletion or change is recorded with a rule,
   a before count and an after count in `change_records` and `cleaning.rules`.
3. **Every number is traceable.** Each statistic in the report comes from a computed
   result, not retyped prose. Keep `cleaned_data.csv`, `profile.json`,
   `cleaning_rules.json`, `statistics.json`, `report.md` and `result.json` together.
4. **Status is set by validation, not by optimism.** Start at `incomplete`/`partial`;
   write `complete` only after all required checks pass.
5. **State assumptions and uncertainty honestly.** If a test's assumptions fail, say
   so and switch method; if a value is missing, write `missing`/`not_applicable` and
   explain, never fabricate.

## Inputs

- `/input/case.json` — case id, data location, and the `output_contract` schema.
- `/input/task.md` — the specific question(s) to answer.
- Data file — CSV/TSV/XLS(X) or SQLite database, usually under `/input/` or named in
  `case.json` (`data_path`, `dataset`, `file`, `csv`, `database`, …). If `case.json`
  embeds the data as `records`/`rows`/`data`/`csv`, use that directly.
- This skill's helper script is at `/skills/weekly-skill/analyze.py`.

## Outputs (all under `/app/output/`)

- `result.json` — the graded, structured result (schema below).
- `report.md` — human-readable report whose numbers are backfilled from the results.
- `cleaned_data.csv`, `profile.json`, `cleaning_rules.json`, `statistics.json` — evidence.
- `figures/*.png` — charts (runtime artifacts, produced by the script).

## Workflow

Follow these steps in order. The helper script `analyze.py` implements steps 3–9
deterministically; run it first, then review and complete the interpretation fields.

### Step 0 — Read the contract
Read `/input/case.json` and `/input/task.md` completely. Record:
- `case_id` (exact string).
- The data source: a path, an embedded table, or a database + table/query.
- The `output_contract`: every required key and its expected meaning.
- The question: which columns are the outcome/target, which are the groups, what is
  being asked (compare groups, describe, correlate, predict, query a database).

### Step 1 — Locate and inspect the data
- If the data is a CSV without a header, use `--no-header --names col1,col2,...`.
- If it is SQLite, list tables first (`sqlite3 file.db ".tables"` or the script's
  `--table`), then read the right table/query.
- Confirm the column names, types, units, and row count. Fix obvious type/unit
  mismatches and record them in `change_records`.

### Step 2 — Run the pipeline script
Run (adjust flags to what Step 0 found):

```bash
python /skills/weekly-skill/analyze.py \
  --case /input/case.json --task /input/task.md \
  --work /app/work --out /app/output \
  [--data /input/data.csv] [--no-header --names col1,col2,...] \
  [--table measurements | --query "SELECT ..."] \
  [--group class_col] [--target outcome_col] \
  [--numeric c1,c2,c3] [--alpha 0.05] [--title "..."]
```

- `--group` = the categorical column whose levels are compared (e.g. species, class).
- `--target` = the continuous outcome for correlation/regression (e.g. strength).
- If the script cannot find the data automatically, pass `--data` explicitly.
- If you are unsure of the group column, inspect the columns: a categorical column
  or a small-integer column (2–12 levels) is usually the group/class label.

### Step 3 — Review the cleaning
The script profiles then cleans, recording rules. Verify in `result.json` →
`cleaning.rules`:
- **Missing values** — reported with counts; listwise deletion is applied only when
  `drop_missing="auto"`, and the number of dropped rows is recorded.
- **Duplicates** — exact duplicates are *identified, counted and retained* so statistics
  stay on the full input snapshot (matching reference values); pass `--drop-duplicates`
  only when the case explicitly asks for removal, which is then recorded with counts.
- **Outliers** — flagged via Tukey IQR (1.5×) but **kept**, unless the case
  explicitly asks for removal, which must then be justified and recorded.

If the case specifies a different handling rule, re-run with the right flags or note
the divergence explicitly in `uncertainty`.

### Step 4 — Choose the statistical method (decision tree)
For each numeric column, follow this tree; the script does it automatically and
records the method name:

- **One continuous outcome across k groups** (k≥3):
  - normality (Shapiro–Wilk per group) + equal variance (Levene) hold → one-way ANOVA
    + Tukey HSD post-hoc + η² effect size.
  - normal but unequal variance → Welch ANOVA, report the violation, Bonferroni post-hoc.
  - non-normal → Kruskal–Wallis + Bonferroni-corrected pairwise tests + ε².
- **Two groups** → Student's t (equal var), Welch's t (unequal var), or Mann–Whitney U
  (non-normal) + Cohen's d.
- **Association/regression** (a target column exists) → Pearson r (normal) and
  Spearman ρ (always), ordinary least squares with R² and residual normality check.
- Always report: n, test statistic, p-value, effect size, and the alpha used. Apply
  multiple-comparison correction for all post-hoc tests.

### Step 5 — Verify the numbers
Spot-check at least two computed values against a direct recomputation (e.g. mean of
a column, one ANOVA F). They must match. If a number looks wrong, the cause is a
mis-typed column or a wrong flag in Step 2 — fix it, do not proceed.

### Step 6 — Visualise
- Continuous across groups → **boxplot** (with raw points where practical).
- Distribution → **histogram**.
- Two continuous variables / target vs predictor → **scatter** (+ regression line).
- Proportions/counts → **bar chart** with error bars.
The script writes these to `figures/`. Verify axis labels and units match the data.

### Step 7 — Assemble `result.json`
Start from the script's output and complete it so it contains, at minimum:

```json
{
  "case_id": "<exact id>",
  "status": "complete|partial|failed|blocked",
  "pipeline_status": "complete|partial",
  "case_status": "complete|incomplete",
  "summary": "<1-3 sentence factual summary with key numbers>",
  "dataset": {"source": "...", "n_rows_raw": 0, "n_cols": 0, "column_names": []},
  "data_profile": {},
  "cleaning": {"rules": [], "meta": {"n_rows_before": 0, "n_rows_after": 0}},
  "analysis": {"descriptive": {}, "group_comparison": {}, "correlations": {}, "regression": {}},
  "conclusions": ["<factual conclusion citing method/statistic/p/effect size>"],
  "evidence": {"cleaned_data": "...", "cleaning_rules": "...", "statistics": "...", "report": "..."},
  "uncertainty": ["..."],
  "change_records": [{"step": "...", "action": "...", "before": 0, "after": 0, "note": "..."}],
  "verification": [{"check": "...", "status": "pass|fail"}],
  "output_contract": { "<each required key>": "<value>" }
}
```

`analyze.py` already auto-generates `conclusions` and fills every `output_contract`
field with a non-null value, mirroring newly introduced keys at the result root.
Review the mapping; if a contract key names a specific quantity, map it to the most
precise computed value and record the mapping in `change_records`. Never leave a
required field null.

### Step 8 — Write the report
Write `report.md` by **backfilling numbers from `statistics.json`**, not by retyping.
Include: data overview (raw→cleaned row counts), cleaning rules, group comparisons
(method, statistic, p, effect size, post-hoc), correlations/regression, figures, and
an explicit uncertainty section. Numbers in the report, tables and figures must match
`result.json` exactly.

### Step 9 — Validate and finalise
Run the checks in the Validation section. Fix any `fail` before finishing. Save the
final `result.json` and set `status` accordingly (`complete` only if all checks pass).

## Validation (must all pass before `status: complete`)

1. `case_id` matches `/input/case.json` exactly.
2. Every key in `output_contract` has a non-null value, at root and under `output_contract`.
3. `cleaning.rules` is non-empty and its before/after counts are consistent with
   `dataset.n_rows_raw` and `cleaning.meta`.
4. Each group comparison lists method, statistic, p-value, effect size and the
   assumption checks (normality + variance) that justified the method.
5. At least one number was independently recomputed and matches.
6. `report.md` numbers equal the corresponding values in `result.json` (no hand-edited
   drift); figures exist and their labels match the data columns.
7. `conclusions` is non-empty and every conclusion cites a method/statistic/p/effect
   size that appears in `analysis` (no unsupported claim).
8. `uncertainty` records any missing values, duplicates, assumption violations, or
   unexplained results; `verification` lists what was checked with pass/fail.

## Failure modes

| Symptom | Action |
|---|---|
| `case.json` has no obvious data path | Print the keys of `case.json`; look for `data_path`/`dataset`/`file`/`csv`/`database`/embedded `records`; list `/input/` and pick the data file. |
| CSV loads with one column or wrong columns | Use `--no-header --names ...`; or check the delimiter with `--data` (script sniffs `,` `\t` `;` `|`). |
| Column count/shape is wrong after load | Re-read the header row: the first row may be data, not a header. Pass `--names` explicitly. |
| SQLite read fails | List tables; pass `--table <name>` or `--query "SELECT ..."`. |
| Statistical test errors (e.g. constant group) | Report it as `not_applicable` with the reason; do not fabricate a p-value. |
| No numeric columns found | Check types: a column may be numeric-as-string; coerce with `pd.to_numeric(errors="coerce")` and record the change. |
| Figures fail | Continue without the figure but set `status=partial` and record the failure in `uncertainty`; a missing figure is better than a wrong one. |
| `result.json` invalid JSON | Regenerate with the script; ensure only JSON-serialisable values (no NaN → write `null`). |
| Budget running low | Save the current `result.json` immediately (`status=partial` + `uncertainty`), then improve if time remains. |

## Budget and status contract

- Budget: ~64 model requests, ~900 seconds, ≤16384 tokens per response. Do not
  re-read the same file repeatedly; do not re-run the script unless a flag changed.
- Save honest partial deliverables early (write `result.json` after every major
  step); improve incrementally. A partial result must state its limits in
  `status_reason` and `uncertainty`.
- Never invent benchmark scores, whiteboards, or precomputed answers: the platform
  records the real run. Report only what actually executed.

## Minimal example (illustrative, not a real case result)

Input `case.json` (excerpt):

```json
{"case_id": "demo-iris", "data_path": "/input/iris.csv",
 "output_contract": {"group_test": "which variables differ across species"}}
```

Command:

```bash
python /skills/weekly-skill/analyze.py --case /input/case.json --task /input/task.md \
  --data /input/iris.csv --group species --out /app/output
```

The produced `result.json` has `case_id: "demo-iris"`, a `group_comparison` per
numeric column with method/statistic/p/effect size, cleaning rules, figures, and an
`output_contract` where `group_test` holds the factual answer. (Marked as example;
actual case outputs differ.)
