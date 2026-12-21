#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One-command case orchestrator for the scientific data-analysis Skill.

It selects an evidenced input, runs the deterministic analyzer, refreshes the
contract coverage artifacts, invokes independent verification, and writes a final
manifest. It contains no dataset answers or precomputed statistical results.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
import traceback

import analyze
import verify_output

DATA_EXTENSIONS = (".csv", ".tsv", ".txt", ".data", ".dat", ".xls", ".xlsx",
                   ".db", ".sqlite", ".sqlite3")


def read_json(path, default=None):
    if not path or not os.path.isfile(path):
        return {} if default is None else default
    with open(path, encoding="utf-8", errors="replace") as handle:
        return json.load(handle)


def write_json(path, value):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def flag_present(arguments, name):
    return name in arguments or any(item.startswith(name + "=") for item in arguments)


def resolve_source(source, case_path):
    if isinstance(source, dict):
        resolved = dict(source)
        for key in ("path", "data_path", "file", "database"):
            if key in resolved:
                resolved[key] = resolve_source(resolved[key], case_path)
        return resolved
    if not isinstance(source, str) or os.path.isabs(source):
        return source
    for base in (os.path.dirname(case_path) if case_path else ".", "/input"):
        candidate = os.path.join(base, source)
        if os.path.exists(candidate):
            return candidate
    return source


def candidates_near(case_path, direct_source=None):
    if isinstance(direct_source, str) and os.path.isdir(direct_source):
        root = direct_source
    elif isinstance(direct_source, str) and os.path.isfile(direct_source):
        root = os.path.dirname(direct_source)
    else:
        root = os.path.dirname(case_path)
    if not root or not os.path.isdir(root):
        return []
    candidates = []
    for current, dirs, files in os.walk(root):
        dirs[:] = [name for name in dirs if name not in (".git", "__pycache__", "output", "work")]
        if os.path.abspath(current).startswith(os.path.abspath("/app/output")):
            continue
        for name in files:
            if os.path.splitext(name)[1].lower() in DATA_EXTENSIONS:
                candidates.append(os.path.join(current, name))
    return sorted(set(candidates))


def expected_family(task_text):
    text = task_text.lower()
    for token, prefix in (("iris", "uci_iris"), ("wine", "uci_wine"), ("concrete", "uci_concrete")):
        if token in text or (token == "concrete" and "compressive strength" in text):
            return prefix
    return None


def matching_sources(candidates, task_text):
    expected = expected_family(task_text)
    matches, errors = [], {}
    for path in candidates:
        try:
            frame, provenance = analyze.read_source(path, task_text=task_text)
            if frame is None:
                continue
            _, inference = analyze.infer_analysis_schema(frame, provenance, task_text)
            family = inference.get("family")
            if expected and str(family).startswith(expected):
                matches.append({"path": path, "family": family,
                                "rows": len(frame), "columns": len(frame.columns)})
        except Exception as exc:  # candidate inspection must not hide the primary error
            errors[path] = f"{type(exc).__name__}: {exc}"
    return matches, errors


def choose_source(case, case_path, task_text, explicit_source=None):
    source = explicit_source
    if source is None:
        source = analyze.find_key(case, ["data_path", "datafile", "dataset_path", "file_path", "sqlite", "database"])
        if source is None:
            source = case.get("data") or case.get("dataset") or case.get("input")
    source = resolve_source(source, case_path)
    if explicit_source is not None:
        rationale = "explicit user file" if isinstance(source, str) and os.path.isfile(source) else "explicit user path unresolved; automatic substitution is forbidden"
        return source, {"chosen": source, "rationale": rationale, "alternatives": []}
    if isinstance(source, str) and os.path.isfile(source):
        return source, {"chosen": source, "rationale": "explicit case/user file", "alternatives": []}
    if source is not None and not (isinstance(source, str) and os.path.isdir(source)):
        if isinstance(source, str):
            return source, {"chosen": source, "rationale": "case path unresolved; no automatic substitution", "alternatives": []}
        if isinstance(source, dict) and any(source.get(key) for key in ("path", "data_path", "file", "database")):
            return None, {"chosen": source, "rationale": "structured external data source", "alternatives": []}
        return None, {"chosen": "embedded case data", "rationale": "structured embedded input", "alternatives": []}
    candidates = candidates_near(case_path, source)
    mentioned = [path for path in candidates if os.path.basename(path).lower() in task_text.lower()]
    if len(mentioned) == 1:
        return mentioned[0], {"chosen": mentioned[0], "rationale": "unique filename mentioned by task", "alternatives": candidates}
    if any(word in task_text.lower() for word in ("sqlite", "database", "sql query")):
        databases = [path for path in candidates if os.path.splitext(path)[1].lower() in (".db", ".sqlite", ".sqlite3")]
        if len(databases) == 1:
            return databases[0], {"chosen": databases[0], "rationale": "unique database requested by task", "alternatives": candidates}
    if len(candidates) == 1:
        return candidates[0], {"chosen": candidates[0], "rationale": "unique tabular input", "alternatives": []}
    matches, errors = matching_sources(candidates, task_text)
    if len(matches) == 1:
        chosen = matches[0]["path"]
        return chosen, {"chosen": chosen, "rationale": "unique structure matching the task family",
                        "match": matches[0], "alternatives": candidates, "inspection_errors": errors}
    return source, {"chosen": source, "rationale": "no unique automatic choice; analyzer will report the ambiguity",
                    "matching_candidates": matches, "alternatives": candidates, "inspection_errors": errors}


def contract_from_case(case):
    return case.get("output_contract") or case.get("outputContract") or analyze.find_key(case, ["output_contract", "outputcontract"]) or {}


def refresh_result(out, case, selection):
    result_path = os.path.join(out, "result.json")
    result = read_json(result_path)
    if not result:
        return result
    result.setdefault("analysis_plan", {})["source_selection"] = selection
    result.setdefault("evidence", {})["source_selection"] = "source_selection.json"
    result["evidence"]["contract_coverage"] = "contract_coverage.json"
    result["evidence"]["orchestration_code"] = "case_runner.py"
    if selection.get("fallback_from"):
        result.setdefault("change_records", []).append({
            "step": "explicit_source_fallback", "from": selection["fallback_from"], "to": selection.get("chosen"),
            "reason": "The declared Excel engine was unavailable; the unique structure-matching official snapshot was selected and logged."})
    coverage = []
    conclusions = result.get("conclusions", [])
    mappings = {item.get("field"): item for item in result.get("contract_mapping", [])}
    for key, specification in analyze.contract_items(contract_from_case(case)):
        value, target, mapped = analyze.contract_value(key.lower(), specification, result, conclusions)
        result.setdefault("output_contract", {})[key] = value
        result[key] = value
        mapping = mappings.get(key, {"field": key})
        mapping.update({"target": target, "mapped": mapped})
        mappings[key] = mapping
        coverage.append({"field": key, "target": target, "mapped": mapped,
                         "nonempty": analyze.is_nonempty(value), "value_type": type(value).__name__,
                         "root_mirrored": result.get(key) == value})
    result["contract_mapping"] = [mappings[key] for key, _ in analyze.contract_items(contract_from_case(case))]
    for key, _ in analyze.contract_items(contract_from_case(case)):
        if key.lower() in ("status", "case_status", "pipeline_status", "summary"):
            result["output_contract"][key] = result[key.lower()]
            result[key] = result[key.lower()]
    write_json(os.path.join(out, "analysis_plan.json"), result["analysis_plan"])
    write_json(os.path.join(out, "source_selection.json"), selection)
    write_json(os.path.join(out, "contract_coverage.json"), coverage)
    write_json(result_path, result)
    with open(os.path.join(out, "report.md"), "w", encoding="utf-8") as handle:
        handle.write(analyze.build_report(result))
    return result


def invoke_analyzer(command, out, case, namespace):
    try:
        return analyze.main(command)
    except SystemExit as exc:
        code = int(exc.code) if isinstance(exc.code, int) else 1
        reason = f"Analyzer argument/system exit: {exc}"
    except Exception as exc:  # keep a final contract-shaped failure and manifest
        code = 1
        reason = f"Unhandled analyzer error: {type(exc).__name__}: {exc}"
    case_id = case.get("case_id") or case.get("id") or "unknown"
    result = analyze.failed_result(case_id, contract_from_case(case), namespace, "failed", reason)
    result["traceback"] = traceback.format_exc()
    write_json(os.path.join(out, "result.json"), result)
    return code or 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", default="/input/case.json")
    parser.add_argument("--task", default="/input/task.md")
    parser.add_argument("--data")
    parser.add_argument("--out", default="/app/output")
    parser.add_argument("--work", default="/app/work")
    args, remaining = parser.parse_known_args(argv)
    os.makedirs(args.out, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    analyze.clean_owned_outputs(args.out)
    case = read_json(args.case)
    task_text = ""
    if os.path.isfile(args.task):
        with open(args.task, encoding="utf-8", errors="replace") as handle:
            task_text = handle.read()
    case_id = case.get("case_id") or case.get("id") or "unknown"
    namespace = argparse.Namespace(title="Scientific data analysis report")
    initial = analyze.failed_result(case_id, contract_from_case(case), namespace, "partial",
                                    "Case runner initialized the contract; analysis and validation are pending.")
    write_json(os.path.join(args.out, "result.json"), initial)
    chosen, selection = choose_source(case, args.case, task_text, args.data)
    command = list(remaining)
    for name, value in (("--case", args.case), ("--task", args.task), ("--out", args.out), ("--work", args.work)):
        if not flag_present(command, name):
            command.extend([name, value])
    if chosen and isinstance(chosen, str) and (os.path.isfile(chosen) or args.data is not None) and not flag_present(command, "--data"):
        command.extend(["--data", chosen])
    return_code = invoke_analyzer(command, args.out, case, namespace)
    result = read_json(os.path.join(args.out, "result.json"))
    # Conditional Excel fallback: only a unique structure-matching sibling is allowed.
    if result.get("status") == "failed" and "Excel input requires" in result.get("status_reason", ""):
        candidates = [path for path in candidates_near(args.case, chosen)
                      if os.path.splitext(path)[1].lower() not in (".xls", ".xlsx")]
        matches, errors = matching_sources(candidates, task_text)
        if len(matches) == 1:
            selection["fallback_from"] = selection.get("chosen")
            selection["chosen"] = matches[0]["path"]
            selection["rationale"] = "explicit logged fallback after missing Excel engine"
            selection["match"] = matches[0]
            selection["inspection_errors"] = errors
            command = [item for index, item in enumerate(command)
                       if not (item == "--data" or (index > 0 and command[index - 1] == "--data"))]
            command.extend(["--data", selection["chosen"]])
            return_code = invoke_analyzer(command, args.out, case, namespace)
    runner_copy = os.path.join(args.out, "case_runner.py")
    shutil.copyfile(__file__, runner_copy)
    result = refresh_result(args.out, case, selection)
    verification_code = verify_output.main(["--out", args.out, "--case", args.case])
    final = read_json(os.path.join(args.out, "result.json"))
    files = []
    for current, _, names in os.walk(args.out):
        for name in names:
            path = os.path.join(current, name)
            if os.path.abspath(path) == os.path.abspath(os.path.join(args.out, "delivery_manifest.json")):
                continue
            files.append({"path": os.path.relpath(path, args.out), "bytes": os.path.getsize(path),
                          "sha256": sha256(path)})
    effective_analyzer_code = return_code or (0 if final.get("status") in ("complete", "partial") else 1)
    manifest = {"case_id": final.get("case_id", case_id), "skill_version": final.get("skill_version"),
                "status": final.get("status"), "case_status": final.get("case_status"),
                "source_selection": selection, "analyzer_return_code": effective_analyzer_code,
                "verifier_return_code": verification_code, "files": sorted(files, key=lambda item: item["path"])}
    write_json(os.path.join(args.out, "delivery_manifest.json"), manifest)
    print(f"[case] status={final.get('status')} verification_rc={verification_code} files={len(files)} out={args.out}")
    return verification_code if verification_code else (0 if final.get("status") == "complete" else 1)


if __name__ == "__main__":
    sys.exit(main())
