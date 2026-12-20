# Minimal call example

> This is an **illustrative synthetic example**, not an official case, whiteboard or
> prepared case answer. The numerical excerpt below comes from the six displayed rows.

## 1. Input

`/input/case.json`:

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
Compare the three groups on the numeric variables, handle any missing or duplicate
records, and produce one figure plus a short factual summary.
```

`/input/demo.csv`:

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

python /skills/weekly-skill/verify_output.py \
  --out /app/output --case /input/case.json
```

## 3. Illustrative output excerpt

`/app/output/result.json` (other evidence fields omitted only for brevity):

```json
{
  "case_id": "demo-groups",
  "status": "complete",
  "pipeline_status": "complete",
  "case_status": "complete",
  "analysis_plan": {"group_column": "group", "target_column": null, "alpha": 0.05},
  "cleaning": {
    "rules": [
      {"rule": "keep_missing", "missing_cells": 0, "rows_with_missing": 0},
      {"rule": "duplicates", "n_duplicates": 0, "detail": "No exact duplicate rows."}
    ],
    "meta": {"n_rows_before": 6, "n_rows_after": 6, "missing_policy": "keep"}
  },
  "analysis": {
    "group_comparison": {
      "x": {
        "status": "ok",
        "method": "kruskal_wallis",
        "statistic_name": "H",
        "statistic": 4.571428571428569,
        "p_value": 0.10170139230422694,
        "significant": false,
        "effect_size": {"epsilon_squared": 0.8571428571428568},
        "posthoc_method": "pairwise_mann_whitney_Holm"
      }
    }
  },
  "output_contract": {
    "group_test": {"x": "the complete computed group-comparison object shown above"},
    "cleaning_report": {"rules": "the complete cleaning-rule list shown above"}
  }
}
```

The real `output_contract` values contain the full objects, not the abbreviated strings
used above to keep this example readable. `/app/output/validation.json` records the
independent recomputation checks; a failed check changes the result to `partial`.
Figures and reports are generated from the same six cleaned rows.
