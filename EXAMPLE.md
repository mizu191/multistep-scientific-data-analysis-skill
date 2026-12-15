# Minimal call example

> All values below are **illustrative examples**, not official case outputs.

## 1. Input

`/input/case.json` (excerpt):

```json
{
  "case_id": "demo-groups",
  "data_path": "/input/demo.csv",
  "output_contract": {
    "group_test": "state which variables differ across groups and how",
    "cleaning_report": "how missing values and duplicates were handled"
  }
}
```

`/input/task.md`:

```text
Compare the three groups on the numeric variables, handle any missing or
duplicate records, and produce one figure plus a short factual summary.
```

`/input/demo.csv` (excerpt, with a header):

```csv
group,x,y
A,1.0,2.0
A,1.5,2.2
B,4.0,5.0
B,4.2,5.4
C,7.0,8.0
C,7.5,8.6
```

## 2. Call

```bash
python /skills/weekly-skill/analyze.py \
  --case /input/case.json --task /input/task.md \
  --data /input/demo.csv --group group \
  --work /app/work --out /app/output
```

## 3. Illustrative output (excerpt, marked as example)

`/app/output/result.json`:

```json
{
  "case_id": "demo-groups",
  "status": "complete",
  "summary": "Analysed 6 raw rows (6 after cleaning) with 3 columns; x differs across groups (F=... , p<0.001).",
  "cleaning": {
    "rules": [{"rule": "missing", "detail": "no missing values", "n_missing_cells": 0},
              {"rule": "duplicates", "detail": "no duplicate rows", "n_duplicates": 0}],
    "meta": {"n_rows_before": 6, "n_rows_after": 6}
  },
  "analysis": {
    "group_comparison": {
      "x": {"method": "one_way_anova", "statistic_name": "F", "statistic": 123.4,
            "p_value": 0.0001, "significant": true, "effect_size": {"eta_squared": 0.98},
            "posthoc": []}
    }
  },
  "output_contract": {
    "group_test": "variable x differs across groups (one-way ANOVA, F=123.4, p<0.001, eta^2=0.98)",
    "cleaning_report": "no missing values; no duplicate rows"
  }
}
```

`/app/output/report.md` repeats the same numbers (backfilled, not retyped), and
`/app/output/figures/group_boxplot.png` shows the group comparison.
