#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Independently verify an analyze.py output directory from its saved artifacts.

Usage: python verify_output.py --out /app/output [--case /input/case.json]
The script writes validation.json, records the outcome separately in result.json and
returns non-zero if any required check fails. It never converts a failed check to success.
"""
import argparse
import copy
import hashlib
import json
import math
import os
import re
import sys

import numpy as np
import pandas as pd
from scipy import stats

import analyze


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


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def report_fmt(value, digits=8):
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, int):
        return str(value)
    if finite(value):
        return "0" if value == 0 else f"{value:.{digits}g}"
    return None


def report_p(value):
    return f"{value:.6e}" if finite(value) else None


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
    if isinstance(value, dict):
        if value.get("status") in ("unmapped", "not_computed", "not_applicable"):
            payload = {key: item for key, item in value.items() if key not in ("status", "reason", "available_result_sections")}
            return bool(payload) and any(nonempty(item) for item in payload.values())
        return bool(value) and any(nonempty(item) for item in value.values())
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return any(nonempty(item) for item in value)
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="/app/output")
    parser.add_argument("--case")
    args = parser.parse_args(argv)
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
                "data_profile", "analysis_plan", "cleaning", "analysis", "key_findings", "conclusions",
                "evidence", "uncertainty", "change_records", "verification", "output_contract"]
    record("required result fields exist", all(key in result for key in required),
           [key for key in required if key not in result])
    if args.case and os.path.isfile(args.case):
        case = load_strict(args.case)
        expected_id = case.get("case_id") or case.get("id")
        record("case_id matches case.json", result.get("case_id") == str(expected_id),
               f"expected={expected_id}, actual={result.get('case_id')}")
        case_contract = case.get("output_contract") or case.get("outputContract") or analyze.find_key(case, ["output_contract", "outputcontract"]) or {}
        keys = contract_keys(case_contract)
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
        if "row_count" in lowered or lowered == "n_rows":
            expected_rows = (result.get("cleaning", {}).get("meta", {}).get("n_rows_after")
                             if any(word in lowered for word in ("clean", "after", "analysis_rows"))
                             else result.get("data_profile", {}).get("n_rows"))
            if value != expected_rows:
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
        dataset = result.get("dataset", {})
        profile = result.get("data_profile", {})
        raw_names = [str(column) for column in raw.columns]
        dataset_ok = (dataset.get("n_rows_raw") == len(raw) == profile.get("n_rows")
                      and dataset.get("n_cols") == len(raw.columns) == profile.get("n_cols")
                      and dataset.get("column_names") == raw_names == profile.get("column_names"))
        record("dataset, raw snapshot and profile dimensions/names agree", dataset_ok,
               {"raw_rows": len(raw), "raw_columns": raw_names})
        record("raw duplicate count independently recomputed",
               profile.get("n_duplicated_rows") == int(raw.duplicated().sum()))
        record("cleaning before/after counts match snapshots",
               result.get("cleaning", {}).get("meta", {}).get("n_rows_before") == len(raw)
               and result.get("cleaning", {}).get("meta", {}).get("n_rows_after") == len(clean))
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
    for key in ("raw_snapshot", "cleaned_data", "profile", "cleaning_rules", "statistics", "report",
                "provenance", "analysis_plan", "data_dictionary", "code", "verifier_code", "presentation_code"):
        path = result.get("evidence", {}).get(key)
        if not path or not os.path.isfile(os.path.join(args.out, path)):
            missing_files.append(key)
    query_path = result.get("evidence", {}).get("query")
    if query_path and not os.path.isfile(os.path.join(args.out, query_path)):
        missing_files.append("query")
    for key in ("source_selection", "contract_coverage", "orchestration_code"):
        path = result.get("evidence", {}).get(key)
        if path and not os.path.isfile(os.path.join(args.out, path)):
            missing_files.append(key)
    record("required evidence files exist", not missing_files, missing_files)
    try:
        saved_plan = load_strict(os.path.join(args.out, "analysis_plan.json"))
        dictionary = load_strict(os.path.join(args.out, "data_dictionary.json"))
        record("analysis plan artifact matches result", saved_plan == result.get("analysis_plan"))
        record("data dictionary matches field mapping", dictionary.get("fields") == saved_plan.get("field_mapping"))
        if clean is not None:
            missing_analysis_columns = [field.get("analysis_column") for field in dictionary.get("fields", [])
                                        if field.get("analysis_column") not in clean.columns]
            record("data dictionary columns resolve in cleaned data", not missing_analysis_columns, missing_analysis_columns)
        coverage_path = os.path.join(args.out, "contract_coverage.json")
        if os.path.isfile(coverage_path):
            coverage = load_strict(coverage_path)
            coverage_failures = [item.get("field") for item in coverage
                                 if not item.get("mapped") or not item.get("nonempty") or not item.get("root_mirrored")]
            record("contract coverage audit is complete", len(coverage) == len(keys) and not coverage_failures,
                   coverage_failures)
    except Exception as exc:  # noqa: BLE001
        record("analysis plan and data dictionary readable", False, exc)
    figures = result.get("analysis", {}).get("visualizations", [])
    expected_figures = [item for item in figures if item.get("path")]
    figures_enabled = result.get("analysis_plan", {}).get("figures_enabled", True)
    if figures_enabled:
        failed_figures = [item for item in figures if item.get("error") or not item.get("path")]
        record("at least one successful figure recorded", bool(expected_figures))
        record("no requested figure failed", not failed_figures,
               [item.get("error", "missing path") for item in failed_figures])
        figure_failures = []
        for item in expected_figures:
            path = os.path.join(args.out, item["path"])
            try:
                with open(path, "rb") as handle:
                    if handle.read(8) != b"\x89PNG\r\n\x1a\n":
                        figure_failures.append(item["path"] + ":not_png")
                if item.get("sha256") != file_sha256(path):
                    figure_failures.append(item["path"] + ":hash")
                if item.get("bytes") != os.path.getsize(path):
                    figure_failures.append(item["path"] + ":bytes")
                if clean is not None and item.get("n_rows_input") != len(clean):
                    figure_failures.append(item["path"] + ":input_rows")
                expected_units = result.get("analysis_plan", {}).get("schema_inference", {}).get("units", {})
                if item.get("type") in ("boxplot_with_points", "histogram") and item.get("unit") != expected_units.get(item.get("variable")):
                    figure_failures.append(item["path"] + ":unit")
                if item.get("type") == "scatter_with_ols" and (item.get("x_unit") != expected_units.get(item.get("x"))
                        or item.get("y_unit") != expected_units.get(item.get("y"))):
                    figure_failures.append(item["path"] + ":units")
                if clean is not None and item.get("type") == "boxplot_with_points":
                    variable, group = item.get("variable"), item.get("group")
                    actual = {str(name): int(pd.to_numeric(subset[variable], errors="coerce").dropna().size)
                              for name, subset in clean.groupby(group, dropna=True, observed=True)}
                    if item.get("n_per_group") != actual:
                        figure_failures.append(item["path"] + ":group_n")
                elif clean is not None and item.get("type") == "histogram":
                    actual_n = int(pd.to_numeric(clean[item["variable"]], errors="coerce").dropna().size)
                    if item.get("n") != actual_n:
                        figure_failures.append(item["path"] + ":n")
                elif clean is not None and item.get("type") == "scatter_with_ols":
                    actual_n = len(clean[[item["x"], item["y"]]].apply(pd.to_numeric, errors="coerce").dropna())
                    if item.get("n") != actual_n:
                        figure_failures.append(item["path"] + ":n")
                elif clean is not None and item.get("type") == "count_bar":
                    counts = clean[item["variable"]].value_counts(dropna=False).head(20)
                    actual_counts = {str(key): int(value) for key, value in counts.items()}
                    if item.get("counts") != actual_counts or item.get("n") != int(counts.sum()):
                        figure_failures.append(item["path"] + ":counts")
            except Exception as exc:  # noqa: BLE001
                figure_failures.append(item["path"] + ":" + str(exc))
        record("PNG signatures, hashes and plotted sample sizes verified", not figure_failures, figure_failures)
    else:
        record("figure generation explicitly disabled", True)
    record("all prior pipeline checks passed", all(item.get("status") == "pass" for item in result.get("verification", [])))
    report_path = os.path.join(args.out, "report.md")
    report_text = open(report_path, encoding="utf-8").read() if os.path.isfile(report_path) else ""
    record("report contains conclusions and verification sections",
           all(section in report_text for section in ("## Conclusions", "## Verification")))
    try:
        report_match = False
        canonical = copy.deepcopy(result)
        canonical.pop("independent_validation", None)
        canonical.get("evidence", {}).pop("independent_validation", None)
        expected_report = analyze.build_report(canonical).replace("\r\n", "\n")
        actual_report = report_text.split("\n## Independent validation\n", 1)[0].replace("\r\n", "\n")
        report_match = expected_report == actual_report
        difference = ""
        if not report_match:
            expected_lines = expected_report.splitlines()
            actual_lines = actual_report.splitlines()
            line_number = next((index + 1 for index, (left, right) in enumerate(zip(expected_lines, actual_lines)) if left != right),
                               min(len(expected_lines), len(actual_lines)) + 1)
            difference = f"first mismatch near line {line_number}"
        record("entire pre-validation report deterministically matches result", report_match, difference)
    except Exception as exc:  # noqa: BLE001
        record("entire pre-validation report deterministically matches result", False, exc)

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
    initial_status = result.get("status")
    if not overall:
        if initial_status not in ("failed", "blocked"):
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
    # Validation-dependent contract values are refreshed only after this run finishes.
    for mapping in result.get("contract_mapping", []):
        key = mapping.get("field")
        target = mapping.get("target")
        if key not in contract or key in mirror_mismatches:
            continue
        if target == "exact:verification" or key.lower() in ("verification", "checks"):
            value = result.get("verification", [])
        elif target == "verification":
            value = {"pipeline_checks": result.get("verification", []),
                     "independent_validation": result.get("independent_validation"),
                     "validation_file": "validation.json"}
        else:
            continue
        result[key] = value
        contract[key] = value
    report_path = os.path.join(args.out, "report.md")
    if os.path.isfile(report_path):
        with open(report_path, encoding="utf-8") as handle:
            report = handle.read().split("\n## Independent validation\n", 1)[0]
        report += (f"\n## Independent validation\n- Final case status: {result['status']} / {result['case_status']}.\n"
                   f"- Overall: {validation['status']} "
                   f"({validation['n_pass']} pass, {validation['n_fail']} fail).\n")
        for item in checks:
            report += f"- [{item['status']}] {item['check']}\n"
        status_line = f"- **Status:** `{result['status']}`; case status: `{result['case_status']}`"
        if report_match:
            report = re.sub(r"(?m)^- \*\*Status:\*\*.*$", status_line, report, count=1)
            report = re.sub(r"(?m)^- status:.*$", status_line, report, count=1)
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
