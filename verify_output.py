#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Independently verify an analyze.py output directory from its saved artifacts.

Usage: python verify_output.py --out /app/output [--case /input/case.json]
The script writes validation.json, appends the outcome to result.json and returns
non-zero if any required check fails. It never converts a failed check to success.
"""
import argparse
import json
import math
import os
import re
import sys

import numpy as np
import pandas as pd
from scipy import stats


def load_strict(path):
    def reject(value):
        raise ValueError(f"Non-standard JSON numeric constant: {value}")
    with open(path, encoding="utf-8") as handle:
        return json.load(handle, parse_constant=reject)


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def close(first, second, tolerance=1e-7):
    if first is None or second is None:
        return first is None and second is None
    if not finite(first) or not finite(second):
        return False
    return math.isclose(float(first), float(second), rel_tol=tolerance, abs_tol=1e-10)


def contract_keys(contract):
    if isinstance(contract, dict):
        return [str(key) for key in contract]
    if isinstance(contract, list):
        keys = []
        for item in contract:
            if isinstance(item, str):
                keys.append(item)
            elif isinstance(item, dict) and "name" in item:
                keys.append(str(item["name"]))
            elif isinstance(item, dict):
                keys.extend(str(key) for key in item)
        return keys
    return []


def nonempty(value):
    if value is None:
        return False
    if isinstance(value, dict) and value.get("status") == "unmapped":
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (dict, list)):
        return bool(value)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="/app/output")
    parser.add_argument("--case")
    args = parser.parse_args()
    result_path = os.path.join(args.out, "result.json")
    checks = []

    def record(name, ok, detail=""):
        checks.append({"check": name, "status": "pass" if bool(ok) else "fail", "detail": str(detail)})

    try:
        result = load_strict(result_path)
        record("result.json is strict JSON", True)
    except Exception as exc:  # noqa: BLE001
        print(f"[verify] cannot read strict result.json: {exc}")
        return 2
    required = ["case_id", "status", "pipeline_status", "case_status", "summary", "dataset",
                "data_profile", "analysis_plan", "cleaning", "analysis", "conclusions",
                "evidence", "uncertainty", "change_records", "verification", "output_contract"]
    record("required result fields exist", all(key in result for key in required),
           [key for key in required if key not in result])
    if args.case and os.path.isfile(args.case):
        case = load_strict(args.case)
        expected_id = case.get("case_id") or case.get("id")
        record("case_id matches case.json", result.get("case_id") == str(expected_id),
               f"expected={expected_id}, actual={result.get('case_id')}")
        keys = contract_keys(case.get("output_contract") or case.get("outputContract") or {})
    else:
        keys = contract_keys(result.get("output_contract"))
    contract = result.get("output_contract", {})
    record("all contract fields present", all(key in contract for key in keys),
           [key for key in keys if key not in contract])
    record("contract fields non-empty and mapped", all(nonempty(contract.get(key)) and
           not (isinstance(contract.get(key), dict) and contract[key].get("status") == "unmapped") for key in keys))
    mirror_mismatches = [key for key in keys if key not in result or result[key] != contract.get(key)]
    record("contract fields mirrored exactly at root", not mirror_mismatches, mirror_mismatches)
    semantic_failures = []
    for key in keys:
        lowered = key.lower()
        value = contract.get(key)
        if lowered in ("case_id", "caseid", "id") and value != result.get("case_id"):
            semantic_failures.append(key)
        if lowered in ("status", "pipeline_status", "case_status") and value != result.get(lowered):
            semantic_failures.append(key + ":stale_status")
        if ("row_count" in lowered or lowered == "n_rows") and value != result.get("data_profile", {}).get("n_rows"):
            semantic_failures.append(key + ":wrong_row_count")
    record("reserved contract values match canonical results", not semantic_failures, semantic_failures)

    raw = clean = None
    try:
        raw = pd.read_csv(os.path.join(args.out, "raw_snapshot.csv"))
        clean = pd.read_csv(os.path.join(args.out, "cleaned_data.csv"))
        record("raw and cleaned snapshots readable", True)
        record("raw row count matches profile", len(raw) == result["data_profile"].get("n_rows"),
               f"file={len(raw)}, result={result['data_profile'].get('n_rows')}")
        record("cleaned row count matches cleaning metadata",
               len(clean) == result["cleaning"].get("meta", {}).get("n_rows_after"),
               f"file={len(clean)}, result={result['cleaning'].get('meta', {}).get('n_rows_after')}")
        group_column = result.get("analysis_plan", {}).get("group_column")
        actual_counts = ({str(key): int(value) for key, value in clean[group_column].value_counts().items()}
                         if group_column in clean.columns else {})
        bad_counts = [key for key in keys
                      if ("class_counts" in key.lower() or "group_counts" in key.lower())
                      and contract.get(key) != actual_counts]
        record("contract class/group counts recomputed", not bad_counts, bad_counts)
    except Exception as exc:  # noqa: BLE001
        record("raw and cleaned snapshots readable", False, exc)

    if clean is not None:
        descriptive_failures = []
        for column, expected in result.get("analysis", {}).get("descriptive", {}).items():
            if column not in clean.columns or expected.get("mean") is None:
                continue
            values = pd.to_numeric(clean[column], errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
            if len(values) != expected.get("n") or not close(values.mean(), expected.get("mean")):
                descriptive_failures.append(column)
            if len(values) > 1 and not close(values.std(ddof=1), expected.get("std")):
                descriptive_failures.append(column + ":std")
        record("descriptive n/mean/std recomputed from cleaned_data.csv", not descriptive_failures,
               descriptive_failures)

        group = result.get("analysis_plan", {}).get("group_column")
        group_failures = []
        for column, expected in result.get("analysis", {}).get("group_comparison", {}).items():
            if str(column).startswith("_") or not isinstance(expected, dict) or expected.get("status") != "ok":
                continue
            if group not in clean.columns or column not in clean.columns:
                group_failures.append(column + ":missing_column")
                continue
            pairs = []
            for label in expected.get("group_names", []):
                subset = clean.loc[clean[group].astype(str) == str(label), column]
                values = pd.to_numeric(subset, errors="coerce").replace([np.inf, -np.inf], np.nan).dropna().to_numpy(float)
                pairs.append(values)
                saved = expected.get("descriptive", {}).get(label, {})
                if len(values) != saved.get("n") or not close(values.mean() if len(values) else None, saved.get("mean")):
                    group_failures.append(column + ":" + label + ":mean")
            method = expected.get("method")
            try:
                if method == "one_way_anova":
                    actual = stats.f_oneway(*pairs).statistic
                elif method == "welch_anova":
                    actual = stats.f_oneway(*pairs, equal_var=False).statistic
                elif method == "kruskal_wallis":
                    actual = stats.kruskal(*pairs).statistic
                elif method == "student_t_test":
                    actual = stats.ttest_ind(*pairs, equal_var=True).statistic
                elif method == "welch_t_test":
                    actual = stats.ttest_ind(*pairs, equal_var=False).statistic
                elif method == "mann_whitney_u":
                    actual = stats.mannwhitneyu(*pairs, alternative="two-sided", method="auto").statistic
                else:
                    continue
                if not close(actual, expected.get("statistic"), 1e-6):
                    group_failures.append(column + ":statistic")
            except TypeError:
                if method == "welch_anova":
                    group_failures.append(column + ":verifier_scipy_too_old")
            except Exception as exc:  # noqa: BLE001
                group_failures.append(column + ":" + str(exc))
        record("group labels, means and omnibus statistics independently recomputed", not group_failures,
               group_failures)

        correlation_failures = []
        for key, expected in result.get("analysis", {}).get("correlations", {}).get("pearson", {}).items():
            if expected.get("status") != "ok":
                continue
            first, second = key.split("|", 1)
            if first not in clean or second not in clean:
                correlation_failures.append(key + ":missing")
                continue
            subset = clean[[first, second]].apply(pd.to_numeric, errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
            actual = stats.pearsonr(subset[first], subset[second])
            if len(subset) != expected.get("n") or not close(actual.statistic, expected.get("r")):
                correlation_failures.append(key)
        record("Pearson correlations independently recomputed", not correlation_failures,
               correlation_failures)

        regression = result.get("analysis", {}).get("regression", {})
        if regression.get("status") in ("ok", "partial"):
            features = regression.get("features", [])
            target = regression.get("target")
            model_columns = regression.get("complete_case_columns", features + [target])
            subset = clean[model_columns].apply(pd.to_numeric, errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
            y = subset[target].to_numpy(float)
            design = np.column_stack([np.ones(len(y)), subset[features].to_numpy(float)])
            beta = np.linalg.pinv(design) @ y
            residual = y - design @ beta
            r_squared = 1 - np.sum(residual ** 2) / np.sum((y - y.mean()) ** 2)
            record("OLS R-squared independently recomputed", close(r_squared, regression.get("r_squared"), 1e-6),
                   f"actual={r_squared}, expected={regression.get('r_squared')}")

    missing_files = []
    for key in ("raw_snapshot", "cleaned_data", "profile", "cleaning_rules", "statistics", "report", "provenance", "code", "verifier_code"):
        path = result.get("evidence", {}).get(key)
        if not path or not os.path.isfile(os.path.join(args.out, path)):
            missing_files.append(key)
    record("required evidence files exist", not missing_files, missing_files)
    figures = result.get("analysis", {}).get("visualizations", [])
    expected_figures = [item for item in figures if item.get("path")]
    figures_enabled = result.get("analysis_plan", {}).get("figures_enabled", True)
    if figures_enabled:
        failed_figures = [item for item in figures if item.get("error") or not item.get("path")]
        record("at least one successful figure recorded", bool(expected_figures))
        record("no requested figure failed", not failed_figures,
               [item.get("error", "missing path") for item in failed_figures])
        record("all recorded figure files exist", all(os.path.isfile(os.path.join(args.out, item["path"])) for item in expected_figures))
    else:
        record("figure generation explicitly disabled", True)
    record("all prior pipeline checks passed", all(item.get("status") == "pass" for item in result.get("verification", [])))
    record("report contains conclusions and verification sections",
           os.path.isfile(os.path.join(args.out, "report.md")) and
           all(section in open(os.path.join(args.out, "report.md"), encoding="utf-8").read()
               for section in ("## Conclusions", "## Verification")))

    overall = all(item["status"] == "pass" for item in checks)
    validation = {"status": "pass" if overall else "fail", "checks": checks,
                  "n_pass": sum(item["status"] == "pass" for item in checks),
                  "n_fail": sum(item["status"] == "fail" for item in checks)}
    with open(os.path.join(args.out, "validation.json"), "w", encoding="utf-8") as handle:
        json.dump(validation, handle, ensure_ascii=False, indent=2, allow_nan=False)
    if mirror_mismatches:
        # Leave the suspect result byte-for-byte untouched so repeated verification
        # cannot launder a mismatch into a pass by synchronising it ourselves.
        print(f"[verify] fail: contract/root mismatch preserved: {mirror_mismatches}")
        return 1
    result["independent_validation"] = validation
    result.setdefault("evidence", {})["independent_validation"] = "validation.json"
    if not overall:
        result["status"] = "partial"
        result["case_status"] = "incomplete"
        if "independent validation failed" not in result.get("status_reason", ""):
            result["status_reason"] = (result.get("status_reason", "") + "; independent validation failed").strip("; ")
    elif result.get("pipeline_status") == "complete":
        result["status"] = "complete"
        result["case_status"] = "complete"
        result["status_reason"] = ""
    # Synchronise only fields changed by this verifier. Pre-existing mirror mismatches
    # are evidence of tampering/error and must remain failures, never be overwritten.
    reserved = {"status": "status", "case_status": "case_status",
                "pipeline_status": "pipeline_status", "summary": "summary",
                "evidence": "evidence", "sources": "evidence"}
    for key in keys:
        if key in mirror_mismatches or key not in contract:
            continue
        target = reserved.get(key.lower())
        if target:
            result[key] = result[target]
            contract[key] = result[target]
    report_path = os.path.join(args.out, "report.md")
    if os.path.isfile(report_path):
        with open(report_path, encoding="utf-8") as handle:
            report = handle.read().split("\n## Independent validation\n", 1)[0]
        report += (f"\n## Independent validation\n- Final case status: {result['status']} / {result['case_status']}.\n"
                   f"- Overall: {validation['status']} "
                   f"({validation['n_pass']} pass, {validation['n_fail']} fail).\n")
        for item in checks:
            report += f"- [{item['status']}] {item['check']}\n"
        report = re.sub(r"(?m)^- status: `[^`]*`$", f"- status: `{result['status']}`", report, count=1)
        with open(report_path, "w", encoding="utf-8") as handle:
            handle.write(report)
    with open(result_path, "w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2, allow_nan=False)
    print(f"[verify] {validation['status']}: {validation['n_pass']} pass, {validation['n_fail']} fail")
    for item in checks:
        if item["status"] == "fail":
            print(f"  FAIL {item['check']}: {item.get('detail', '')}")
    return 0 if overall else 1


if __name__ == "__main__":
    sys.exit(main())
