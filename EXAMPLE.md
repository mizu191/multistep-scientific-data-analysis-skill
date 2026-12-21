# Minimal call example

> **Illustrative synthetic example only.** This is not an official case, whiteboard,
> prepared answer or formal test output. The displayed statistic is computed from the six
> synthetic rows below; other fields are abbreviated for readability.

## Input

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
Compare the three groups on the numeric variables, report missing/duplicate handling,
and produce figures plus a factual summary.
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

## Call

```bash
python /skills/weekly-skill/case_runner.py
```

No group or test flag is required: the runner reads the actual `group` column, writes an
analysis plan, executes the pipeline and independently verifies the delivery. Explicit
`--group group` may be added to override inference.

## Illustrative output excerpt

`/app/output/result.json`:

```json
{
  "case_id": "demo-groups",
  "status": "complete",
  "pipeline_status": "complete",
  "case_status": "complete",
  "summary": "Analysed 6 raw rows and 3 columns; 6 rows remained under the declared cleaning policy. 0 of 2 tested outcomes remained significant after cross-variable Benjamini–Hochberg correction.",
  "analysis": {
    "group_comparison": {
      "x": {
        "status": "ok",
        "method": "kruskal_wallis",
        "statistic_name": "H",
        "statistic": 4.571428571428569,
        "p_value": 0.10170139230422694,
        "effect_size": {"epsilon_squared": 0.8571428571428568},
        "posthoc_method": "pairwise_mann_whitney_Holm"
      }
    }
  },
  "output_contract": {
    "group_test": "full computed group-comparison object",
    "cleaning_report": "full computed cleaning object"
  }
}
```

The two quoted contract values above are abbreviations, not literal pipeline strings. The
actual output contains complete objects and mirrors them at the result root. It also writes
`report.md`, `analysis_plan.json`, `data_dictionary.json`, `source_selection.json`,
`contract_coverage.json`, raw/cleaned CSVs, figures, executable copies, `validation.json`,
`delivery_manifest.json` and, after the agent reviews the run, `case_review.md`.

For a documented manual result correction, re-render and reverify rather than editing the
report independently:

```bash
python /skills/weekly-skill/reporting.py --out /app/output
python /skills/weekly-skill/verify_output.py --out /app/output --case /input/case.json
```
