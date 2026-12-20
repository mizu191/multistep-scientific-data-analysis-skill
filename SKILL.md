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
- Data file — CSV/TSV or SQLite database, usually under `/input/` or named in
  `case.json` (`data_path`, `dataset`, `file`, `csv`, `database`, …). XLS(X) requires
  an installed pandas Excel engine; otherwise explicitly select an official CSV/SQLite
  snapshot if supplied and record the source change. Embedded `records`/`rows`/`data`/`csv`
  are used directly.
- This skill's helper script is at `/skills/weekly-skill/analyze.py`.

## Outputs (all under `/app/output/`)

- `result.json` — the graded, structured result (schema below).
- `report.md` — human-readable report whose numbers are backfilled from the results.
- `cleaned_data.csv`, `raw_snapshot.csv`, `profile.json`, `cleaning_rules.json`,
  `statistics.json`, `provenance.json` — evidence and versioned inputs.
- `validation.json` — independent artifact-based recomputation by `verify_output.py`.
- `analyze.py`, `verify_output.py` — exact executable copies used for the case.
- `figures/*.png` — charts (runtime artifacts, produced by the script).

## Workflow

Follow these steps in order. `analyze.py` implements the core import, cleaning,
statistics, visualisation and report stages; `verify_output.py` independently reopens
and checks the saved artifacts. Run the pipeline first, then complete interpretation
and contract mapping before the final verification.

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
- **Missing values** — retained by default; each outcome/group, correlation pair and
  regression model uses its own recorded complete cases. Use `--missing listwise` only
  when the case explicitly requires whole-table deletion; row counts are recorded.
- **Duplicates** — exact duplicates are *identified, counted and retained* so statistics
  stay on the full input snapshot; pass `--drop-duplicates` only when the case explicitly
  asks for removal, which is then recorded with counts.
- **Outliers** — flagged with source row indices via Tukey IQR (1.5×) and retained.
  Zero-IQR variables are still checked. The pipeline never silently removes outliers.

If the case specifies a different handling rule, re-run with the right flags or note
the divergence explicitly in `uncertainty`.

### Step 4 — Choose the statistical method (decision tree)
For each numeric column, follow this tree; the script does it automatically and
records the method name:

- **One continuous outcome across k groups** (k≥3):
  - normality (Shapiro–Wilk per group) + equal variance (median-centred Levene) hold →
    one-way ANOVA + Tukey HSD + η².
  - normal but unequal variance → an actual Welch ANOVA (with Welch df) + Games–Howell
    when supported, otherwise pairwise Welch t with Holm correction.
  - non-normal or normality not assessable → Kruskal–Wallis + pairwise Mann–Whitney U
    with Holm correction + ε².
- **Two groups** → Student's t (equal variance), Welch's t (unequal variance), or
  Mann–Whitney U (non-normal) + Cohen's d or rank-biserial effect, respectively.
- **Association/regression** → pairwise-complete Pearson r and Spearman ρ with n per
  pair; OLS reports coefficients, 95% CIs, R², adjusted R², residual diagnostics,
  matrix rank and condition number. Constant/collinear inputs are handled explicitly.
- Omnibus p-values receive BH correction across variables; pairwise p-values are
  adjusted within each variable. Raw and adjusted p-values are both retained at full
  floating-point precision. Undefined tests are `not_applicable`, never `p=0` or a
  negative finding. Report method, n, statistic, p, effect size and alpha.

### Step 5 — Verify the numbers
Run the independent verifier; it reopens the saved CSV/JSON files and recomputes means,
standard deviations, group labels and statistics, correlations and OLS R². It also
checks strict JSON, contract/root equality, evidence paths and actual image files:

```bash
python /skills/weekly-skill/verify_output.py --out /app/output --case /input/case.json
```

Any failed check must be fixed or explicitly carried as `partial`; do not proceed on a
self-declared success. A pre-existing root/contract mismatch leaves `result.json`
untouched and fails on every run, preventing verification from hiding tampering.
Run the verifier again after every legitimate manual result edit.

### Step 6 — Visualise
- Continuous across groups → **boxplot** (with raw points where practical).
- Distribution → **histogram**.
- Two continuous variables / target vs predictor → **scatter** (+ regression line).
- Proportions/counts → **bar chart** of observed counts (do not invent error bars).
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

`analyze.py` auto-generates conclusions and maps contract fields by both field name and
specification text. Every original key is retained and mirrored at the root. An
`unmapped` value is an explicit blocker, not a fabricated answer: inspect the case task,
replace it with the requested computed quantity, record the mapping in `change_records`,
and rerun `verify_output.py`. Reserved `status`/`case_status` fields are synchronised only
after final validation.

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
5. `verify_output.py` passes from the saved artifacts, including independent numerical
   recomputation and strict JSON parsing.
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
| SQLite read fails | List tables; pass `--table <name>` or `--query "SELECT ..."`. Multiple tables without an unambiguous task mention stop as `failed`; never silently use the alphabetically first table. |
| Explicit group/target column missing | Confirm the data dictionary and exact field mapping. The script returns `blocked`; do not substitute another column silently. |
| Excel engine unavailable | Use an official CSV/SQLite snapshot explicitly and record the source change, or install a permitted Excel engine. Never substitute a similarly named file silently. |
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
python /skills/weekly-skill/verify_output.py --out /app/output --case /input/case.json
```

The produced `result.json` has `case_id: "demo-iris"`, a `group_comparison` per
numeric column with method/statistic/p/effect size, cleaning rules, figures, and an
`output_contract` where `group_test` holds the factual answer. (Marked as example;
actual case outputs differ.)
