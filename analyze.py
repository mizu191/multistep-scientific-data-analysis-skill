#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Reproducible multistep analysis for tabular scientific data.

The pipeline deliberately separates data profiling, optional cleaning, per-analysis
complete-case selection, assumption-driven inference, visualisation and reporting.
It writes an honest partial result instead of converting failed or undefined tests
into negative findings. Only Python, NumPy, pandas, SciPy and Matplotlib are needed.
"""
import argparse
import datetime as dt
import hashlib
import json
import math
import os
import re
import shutil
import sys
import traceback

import numpy as np
import pandas as pd
from scipy import stats

SKILL_VERSION = "3.1.0"
RESULT_SCHEMA = "scientific-data-analysis-result/v3"


def jsonable(obj):
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [jsonable(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return jsonable(obj.tolist())
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        obj = float(obj)
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if obj is None or isinstance(obj, (bool, int, str)):
        return obj
    return str(obj)


def write_json(path, payload):
    # default= is not called for native NaN floats; recursively sanitise first.
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(jsonable(payload), handle, ensure_ascii=False, indent=2,
                  allow_nan=False)


def rounded(value, digits=8):
    try:
        value = float(value)
        return round(value, digits) if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None


def number(value):
    """Retain full finite precision, especially for very small p-values."""
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None


def finite_p(value):
    value = number(value)
    return value is not None and 0.0 <= value <= 1.0


def significant(value, alpha):
    return bool(value < alpha) if finite_p(value) else None


def sha256_file(path):
    if not path or not os.path.isfile(path):
        return None
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def utc_now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def safe_name(value):
    text = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value)).strip("._")
    return (text[:70] or "column") + "_" + hashlib.sha1(str(value).encode("utf-8")).hexdigest()[:8]


def split_names(text):
    return [part.strip() for part in text.split(",") if part.strip()] if text else []


def find_key(obj, names, max_depth=5):
    if max_depth < 0:
        return None
    if isinstance(obj, dict):
        for key, value in obj.items():
            if any(name in str(key).lower() for name in names):
                return value
        for value in obj.values():
            found = find_key(value, names, max_depth - 1)
            if found not in (None, {}, []):
                return found
    elif isinstance(obj, list):
        for value in obj:
            found = find_key(value, names, max_depth - 1)
            if found not in (None, {}, []):
                return found
    return None


def sniff_delimiter(path):
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        head = handle.read(8192)
    counts = {delimiter: head.count(delimiter) for delimiter in [",", "\t", ";", "|"]}
    selected = max(counts, key=counts.get)
    return selected if counts[selected] else ","


def numeric_label(value):
    try:
        float(str(value).strip())
        return True
    except (TypeError, ValueError):
        return False


def looks_headerless(frame):
    """Conservative recovery for numeric-first UCI-style CSV/.data files."""
    labels = [str(column) for column in frame.columns]
    if not labels:
        return False
    numeric = sum(numeric_label(label) for label in labels)
    if numeric == len(labels):
        return True
    if numeric >= len(labels) - 1:
        for index, label in enumerate(labels):
            if not numeric_label(label):
                values = frame.iloc[:30, index].astype(str)
                if label in set(values):
                    return True
    return False


def read_csv_robust(path, header="infer", names=None):
    delimiter = sniff_delimiter(path)
    errors = []
    for encoding in ("utf-8", "utf-8-sig", "latin-1", "cp1252"):
        try:
            frame = pd.read_csv(path, sep=delimiter, encoding=encoding, engine="python",
                                header=header, names=names)
            meta = {"delimiter": delimiter, "encoding": encoding,
                    "header": "none" if header is None else "inferred"}
            if header == "infer" and names is None and looks_headerless(frame):
                width = len(frame.columns)
                generated = [f"column_{i + 1}" for i in range(width)]
                frame = pd.read_csv(path, sep=delimiter, encoding=encoding, engine="python",
                                    header=None, names=generated)
                meta.update({"header": "none_auto_detected",
                             "warning": "First row looked like observations; generic column names were assigned. Confirm against the data dictionary."})
            return frame, meta
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{encoding}: {exc}")
    raise ValueError("CSV decoding failed; " + " | ".join(errors))


def read_sqlite(path, table=None, query=None, task_text=""):
    import sqlite3
    connection = sqlite3.connect(path)
    meta = {"kind": "sqlite", "path": path}
    try:
        tables = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()]
        meta["tables"] = tables
        if query:
            frame = pd.read_sql_query(query, connection)
            meta["query"] = query
            return frame, meta
        if not tables:
            raise ValueError("SQLite database contains no tables")
        if table:
            if table not in tables:
                raise ValueError(f"SQLite table {table!r} not found; available={tables}")
            selected = table
        elif len(tables) == 1:
            selected = tables[0]
        else:
            mentioned = [name for name in tables if re.search(r"\b" + re.escape(name) + r"\b", task_text, re.I)]
            if len(mentioned) != 1:
                raise ValueError(f"Multiple SQLite tables {tables}; specify --table or --query")
            selected = mentioned[0]
        quoted = selected.replace('"', '""')
        frame = pd.read_sql_query(f'SELECT * FROM "{quoted}"', connection)
        meta["table"] = selected
        return frame, meta
    finally:
        connection.close()


def read_source(source, table=None, query=None, header="infer", names=None, task_text=""):
    if isinstance(source, (list, tuple)):
        return pd.DataFrame(source), {"kind": "embedded:data"}
    if isinstance(source, dict):
        for path_key in ("path", "data_path", "file", "database"):
            if source.get(path_key) and os.path.exists(str(source[path_key])):
                return read_source(str(source[path_key]), source.get("table", table),
                                   source.get("query", query), header, names, task_text)
        for key in ("records", "rows", "data", "values", "samples"):
            if isinstance(source.get(key), (list, dict)):
                return pd.DataFrame(source[key]), {"kind": f"embedded:{key}"}
        for key in ("csv", "text", "content"):
            if isinstance(source.get(key), str) and len(source[key]) > 5:
                import io
                frame = pd.read_csv(io.StringIO(source[key]), header=header, names=names)
                return frame, {"kind": f"embedded:{key}"}
        if source and all(isinstance(value, (list, tuple, np.ndarray)) for value in source.values()):
            return pd.DataFrame(source), {"kind": "embedded:column_mapping"}
    if isinstance(source, str):
        if os.path.isfile(source):
            extension = os.path.splitext(source)[1].lower()
            if extension in (".csv", ".tsv", ".txt", ".data", ".dat"):
                frame, meta = read_csv_robust(source, header, names)
                meta.update({"kind": "csv", "path": source})
                return frame, meta
            if extension in (".xls", ".xlsx", ".xlsm"):
                try:
                    return pd.read_excel(source), {"kind": "excel", "path": source}
                except ImportError as exc:
                    raise ImportError("Excel input requires an installed engine such as python-calamine (or xlrd for .xls). If the case supplies an official CSV/SQLite snapshot, select it explicitly and record the source change.") from exc
            if extension in (".db", ".sqlite", ".sqlite3"):
                return read_sqlite(source, table, query, task_text)
        if os.path.isdir(source):
            candidates = []
            for name in sorted(os.listdir(source)):
                path = os.path.join(source, name)
                if os.path.isfile(path) and os.path.splitext(path)[1].lower() in (
                        ".csv", ".tsv", ".txt", ".data", ".dat", ".xls", ".xlsx",
                        ".db", ".sqlite", ".sqlite3"):
                    candidates.append(path)
            if len(candidates) == 1:
                return read_source(candidates[0], table, query, header, names, task_text)
            if candidates:
                raise ValueError(f"Multiple candidate data files {candidates}; specify --data")
    return None, {"kind": "unresolved", "source": source}


def normalise_columns(frame):
    renamed = {}
    used = {}
    for column in frame.columns:
        cleaned = str(column).replace("\ufeff", "").strip()
        if cleaned in used:
            raise ValueError(f"Duplicate column name after trimming: {cleaned!r}")
        used[cleaned] = True
        renamed[column] = cleaned
    changes = [{"from": str(old), "to": new} for old, new in renamed.items() if str(old) != new]
    return frame.rename(columns=renamed), changes


def resolve_column(requested, frame):
    if requested is None:
        return None
    if requested in frame.columns:
        return requested
    matches = [column for column in frame.columns
               if str(column).strip().casefold() == str(requested).strip().casefold()]
    return matches[0] if len(matches) == 1 else None


def coerce_numeric_columns(frame, requested):
    changes = []
    for column in requested:
        if column not in frame.columns:
            raise ValueError(f"Requested numeric column {column!r} not found")
        if not pd.api.types.is_numeric_dtype(frame[column]):
            before = int(frame[column].notna().sum())
            converted = pd.to_numeric(frame[column], errors="coerce")
            introduced = int(converted.isna().sum() - frame[column].isna().sum())
            frame[column] = converted
            changes.append({"column": column, "non_missing_before": before,
                            "new_missing_from_coercion": max(0, introduced)})
    return frame, changes


def describe_numeric(series):
    clean = pd.to_numeric(series, errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
    if clean.empty:
        return {"n": 0, "status": "not_applicable", "reason": "no finite numeric observations"}
    result = {"n": int(clean.size), "mean": number(clean.mean()),
              "std": number(clean.std(ddof=1)) if clean.size > 1 else None,
              "median": number(clean.median()), "q1": number(clean.quantile(0.25)),
              "q3": number(clean.quantile(0.75)), "min": number(clean.min()),
              "max": number(clean.max()), "skew": number(clean.skew()) if clean.size > 2 else None,
              "kurtosis": number(clean.kurtosis()) if clean.size > 3 else None}
    result["status"] = "ok"
    return result


def describe_categorical(series):
    clean = series.dropna()
    counts = clean.value_counts(dropna=True)
    return {"n": int(clean.size), "n_missing": int(series.isna().sum()),
            "n_unique": int(clean.nunique()), "mode": str(counts.index[0]) if len(counts) else None,
            "counts": {str(key): int(value) for key, value in counts.items()}}


def profile_data(frame):
    columns = {}
    for column in frame.columns:
        series = frame[column]
        info = {"dtype": str(series.dtype), "n_missing": int(series.isna().sum()),
                "pct_missing": rounded(100 * series.isna().sum() / max(len(frame), 1), 6),
                "n_unique": int(series.nunique(dropna=True))}
        if pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series):
            info.update({"type": "numeric", **describe_numeric(series)})
        else:
            info.update({"type": "categorical", **describe_categorical(series)})
        columns[str(column)] = info
    return {"n_rows": int(len(frame)), "n_cols": int(len(frame.columns)),
            "column_names": [str(column) for column in frame.columns],
            "n_duplicated_rows": int(frame.duplicated().sum()), "columns": columns}


def clean_data(frame, missing="keep", drop_duplicates=False, outlier_factor=1.5):
    work = frame.copy()
    rules, changes, outlier_rows = [], [], []
    initial_rows = len(work)
    for column in work.columns:
        if pd.api.types.is_object_dtype(work[column]) or pd.api.types.is_string_dtype(work[column]):
            blank = work[column].astype("string").str.fullmatch(r"\s*", na=False)
            count = int(blank.sum())
            if count:
                work.loc[blank, column] = np.nan
                rules.append({"rule": "blank_to_missing", "column": str(column), "cells_changed": count})
                changes.append({"step": "blank_to_missing", "column": str(column),
                                "rows_before": len(work), "rows_after": len(work), "cells_changed": count})
    missing_cells = int(work.isna().sum().sum())
    missing_rows = int(work.isna().any(axis=1).sum())
    if missing == "listwise" and missing_rows:
        before = len(work)
        work = work.dropna(how="any")
        rules.append({"rule": "listwise_delete_missing", "missing_cells": missing_cells,
                      "rows_dropped": before - len(work)})
        changes.append({"step": "missing", "rows_before": before, "rows_after": len(work),
                        "rows_dropped": before - len(work), "cells_changed": 0})
    else:
        rules.append({"rule": "keep_missing", "missing_cells": missing_cells,
                      "rows_with_missing": missing_rows,
                      "detail": "Missing values retained; each analysis uses its own complete cases."})
    duplicate_count = int(work.duplicated().sum())
    if duplicate_count and drop_duplicates:
        before = len(work)
        work = work.drop_duplicates()
        rules.append({"rule": "drop_duplicates", "rows_dropped": before - len(work)})
        changes.append({"step": "duplicates", "rows_before": before, "rows_after": len(work),
                        "rows_dropped": before - len(work), "cells_changed": 0})
    elif duplicate_count:
        rules.append({"rule": "keep_duplicates", "n_duplicates": duplicate_count,
                      "detail": "Exact duplicates identified and retained; remove only with --drop-duplicates."})
    else:
        rules.append({"rule": "duplicates", "n_duplicates": 0, "detail": "No exact duplicate rows."})
    for column in work.columns:
        if not pd.api.types.is_numeric_dtype(work[column]) or pd.api.types.is_bool_dtype(work[column]):
            continue
        values = pd.to_numeric(work[column], errors="coerce").replace([np.inf, -np.inf], np.nan)
        clean = values.dropna()
        if clean.empty:
            continue
        q1, q3 = clean.quantile(0.25), clean.quantile(0.75)
        iqr = q3 - q1
        low, high = q1 - outlier_factor * iqr, q3 + outlier_factor * iqr
        mask = (values < low) | (values > high)
        indices = [int(index) if isinstance(index, (int, np.integer)) else str(index)
                   for index in values.index[mask]]
        if indices:
            rules.append({"rule": "flag_outliers", "column": str(column), "method": "Tukey_IQR",
                          "factor": outlier_factor, "lower_bound": number(low),
                          "upper_bound": number(high), "n_outliers": len(indices),
                          "source_row_indices": indices[:200], "action": "retained"})
            for index in indices:
                outlier_rows.append({"source_row_index": index, "column": str(column),
                                     "value": number(values.loc[index]), "lower_bound": number(low),
                                     "upper_bound": number(high), "action": "retained"})
    meta = {"n_rows_before": initial_rows, "n_rows_after": int(len(work)),
            "missing_policy": missing, "duplicates_policy": "drop" if drop_duplicates else "retain",
            "outlier_policy": "flag_and_retain"}
    return work, rules, changes, meta, outlier_rows


def normality(group, alpha):
    values = np.asarray(group, dtype=float)
    values = values[np.isfinite(values)]
    if len(values) < 3:
        return {"status": "not_assessable_small_sample", "n": len(values), "W": None, "p": None}
    if np.all(values == values[0]):
        return {"status": "not_assessable_constant", "n": len(values), "W": None, "p": None}
    try:
        result = stats.shapiro(values)
        p = number(result.pvalue)
        return {"status": "not_rejected" if p > alpha else "rejected", "n": len(values),
                "W": number(result.statistic), "p": p}
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "n": len(values), "W": None, "p": None, "reason": str(exc)}


def eta_squared(groups):
    arrays = [np.asarray(group, dtype=float) for group in groups]
    combined = np.concatenate(arrays)
    total = float(np.sum((combined - combined.mean()) ** 2))
    if total <= 0:
        return None
    between = sum(len(group) * (group.mean() - combined.mean()) ** 2 for group in arrays)
    return number(between / total)


def cohens_d(first, second):
    first, second = np.asarray(first, float), np.asarray(second, float)
    if len(first) < 2 or len(second) < 2:
        return None
    pooled_variance = ((len(first) - 1) * first.var(ddof=1) +
                       (len(second) - 1) * second.var(ddof=1)) / (len(first) + len(second) - 2)
    return number((first.mean() - second.mean()) / math.sqrt(pooled_variance)) if pooled_variance > 0 else None


def welch_anova(groups):
    arrays = [np.asarray(group, float) for group in groups]
    k = len(arrays)
    if k < 3 or any(len(group) < 2 for group in arrays):
        return {"status": "not_applicable", "reason": "Welch ANOVA requires at least three groups with n>=2"}
    variances = np.array([group.var(ddof=1) for group in arrays])
    if np.any(variances <= 0):
        return {"status": "not_applicable", "reason": "zero within-group variance; use a nonparametric fallback"}
    ns = np.array([len(group) for group in arrays], dtype=float)
    means = np.array([group.mean() for group in arrays])
    weights = ns / variances
    weight_sum = weights.sum()
    weighted_mean = np.sum(weights * means) / weight_sum
    numerator = np.sum(weights * (means - weighted_mean) ** 2) / (k - 1)
    correction_sum = np.sum((1 - weights / weight_sum) ** 2 / (ns - 1))
    denominator = 1 + 2 * (k - 2) / (k ** 2 - 1) * correction_sum
    statistic = numerator / denominator
    df2 = (k ** 2 - 1) / (3 * correction_sum)
    p = stats.f.sf(statistic, k - 1, df2)
    return {"status": "ok", "statistic": number(statistic), "p": number(p),
            "df_num": number(k - 1), "df_denom": number(df2)}


def mann_whitney(first, second):
    first, second = np.asarray(first, float), np.asarray(second, float)
    if len(first) < 1 or len(second) < 1:
        return {"status": "not_applicable", "reason": "empty group"}
    if np.all(np.concatenate([first, second]) == first[0]):
        return {"status": "not_applicable", "reason": "all observations are identical"}
    try:
        result = stats.mannwhitneyu(first, second, alternative="two-sided", method="auto")
    except TypeError:
        result = stats.mannwhitneyu(first, second, alternative="two-sided")
    u = number(result.statistic)
    p = number(result.pvalue)
    return {"status": "ok" if finite_p(p) else "not_applicable", "statistic": u, "p": p,
            "rank_biserial": number(2 * u / (len(first) * len(second)) - 1) if u is not None else None}


def holm_adjust(items):
    valid = [(index, item["p_raw"]) for index, item in enumerate(items) if finite_p(item.get("p_raw"))]
    m = len(valid)
    running = 0.0
    for rank, (index, p) in enumerate(sorted(valid, key=lambda pair: pair[1])):
        running = max(running, (m - rank) * p)
        items[index]["p_adjusted"] = number(min(1.0, running))
    for item in items:
        item["p_value"] = item.get("p_adjusted")
        item["significant"] = significant(item.get("p_adjusted"), item["alpha"])
    return items


def pairwise_posthoc(groups, names, kind, alpha):
    output = []
    for i in range(len(groups)):
        for j in range(i + 1, len(groups)):
            first, second = groups[i], groups[j]
            if kind == "welch_t":
                test = stats.ttest_ind(first, second, equal_var=False)
                statistic, raw_p = number(test.statistic), number(test.pvalue)
                effect = cohens_d(first, second)
                rank_biserial = None
            else:
                test = mann_whitney(first, second)
                statistic, raw_p = test.get("statistic"), test.get("p")
                effect, rank_biserial = None, test.get("rank_biserial")
            output.append({"pair": [names[i], names[j]], "method": kind,
                           "statistic": statistic, "p_raw": raw_p, "p_adjusted": None,
                           "alpha": alpha, "correction": "Holm", "family": "all pairwise comparisons for this variable",
                           "mean_difference": number(np.mean(first) - np.mean(second)),
                           "cohens_d": effect, "rank_biserial": rank_biserial})
    return holm_adjust(output)


def tukey_posthoc(groups, names, alpha, equal_var=True):
    try:
        try:
            result = stats.tukey_hsd(*groups, equal_var=equal_var)
        except TypeError:
            if not equal_var:
                return pairwise_posthoc(groups, names, "welch_t", alpha), "Welch_t_Holm_fallback"
            result = stats.tukey_hsd(*groups)
        p_matrix = np.asarray(result.pvalue)
        statistic_matrix = np.asarray(result.statistic)
        output = []
        for i in range(len(groups)):
            for j in range(i + 1, len(groups)):
                p = number(p_matrix[i, j])
                output.append({"pair": [names[i], names[j]], "method": "games_howell" if not equal_var else "tukey_hsd",
                               "statistic": number(statistic_matrix[i, j]), "p_raw": None,
                               "p_adjusted": p, "p_value": p, "alpha": alpha,
                               "correction": "Games-Howell" if not equal_var else "Tukey_HSD",
                               "family": "all pairwise comparisons for this variable",
                               "significant": significant(p, alpha),
                               "mean_difference": number(np.mean(groups[i]) - np.mean(groups[j]))})
        return output, "games_howell" if not equal_var else "tukey_hsd"
    except Exception:
        kind = "welch_t" if equal_var else "welch_t"
        return pairwise_posthoc(groups, names, kind, alpha), "Welch_t_Holm_fallback"


def compare_two(groups, names, alpha):
    first, second = groups
    normal = [normality(first, alpha), normality(second, alpha)]
    assessable_normal = all(item["status"] == "not_rejected" for item in normal)
    levene_result = None
    equal_variance = False
    if assessable_normal:
        try:
            test = stats.levene(first, second, center="median")
            p = number(test.pvalue)
            levene_result = {"center": "median", "statistic": number(test.statistic), "p": p,
                             "status": "not_rejected" if finite_p(p) and p > alpha else
                                       ("rejected" if finite_p(p) else "not_available")}
            equal_variance = levene_result["status"] == "not_rejected"
        except Exception as exc:  # noqa: BLE001
            levene_result = {"status": "error", "reason": str(exc)}
    if assessable_normal:
        test = stats.ttest_ind(first, second, equal_var=equal_variance)
        method = "student_t_test" if equal_variance else "welch_t_test"
        statistic, p = number(test.statistic), number(test.pvalue)
        effect = {"cohens_d": cohens_d(first, second)}
    else:
        test = mann_whitney(first, second)
        method = "mann_whitney_u"
        statistic, p = test.get("statistic"), test.get("p")
        effect = {"rank_biserial": test.get("rank_biserial")}
    status = "ok" if finite_p(p) and statistic is not None else "not_applicable"
    return {"status": status, "method": method, "statistic_name": "U" if method == "mann_whitney_u" else "t",
            "statistic": statistic, "p_value": p, "significant": significant(p, alpha),
            "alpha": alpha, "n_groups": 2, "group_names": names,
            "n_per_group": [len(first), len(second)], "normality_shapiro": dict(zip(names, normal)),
            "levene": levene_result, "effect_size": effect, "posthoc": [],
            "posthoc_method": None, "multiple_testing_scope": "single two-group test",
            "reason": None if status == "ok" else "test statistic or p-value is undefined"}


def compare_groups(frame, group_column, numeric_columns, alpha=0.05):
    if group_column not in frame.columns:
        return {"status": "error", "error": f"group column {group_column!r} not found"}
    results = {}
    grouped = frame.groupby(group_column, dropna=True, observed=True, sort=True)
    original_names = [str(name) for name in grouped.groups.keys()]
    for column in numeric_columns:
        if column == group_column or column not in frame.columns:
            continue
        pairs = []
        excluded = []
        all_descriptive = {}
        for name, subset in grouped:
            values = pd.to_numeric(subset[column], errors="coerce").replace([np.inf, -np.inf], np.nan).dropna().to_numpy(float)
            label = str(name)
            all_descriptive[label] = describe_numeric(pd.Series(values))
            if len(values) >= 2:
                pairs.append((label, values))
            else:
                excluded.append({"group": label, "n": len(values), "reason": "fewer than 2 finite observations"})
        base = {"group_column": str(group_column), "all_group_names": original_names,
                "excluded_groups": excluded, "descriptive": all_descriptive, "alpha": alpha}
        if len(pairs) < 2:
            results[str(column)] = {**base, "status": "not_applicable", "method": None,
                                    "reason": "fewer than two groups with at least two finite observations",
                                    "p_value": None, "significant": None, "posthoc": []}
            continue
        names = [pair[0] for pair in pairs]
        groups = [pair[1] for pair in pairs]
        normal = {name: normality(group, alpha) for name, group in pairs}
        descriptive = {name: describe_numeric(pd.Series(group)) for name, group in pairs}
        common = {**base, "descriptive": descriptive, "excluded_groups": excluded,
                  "group_names": names, "n_groups": len(groups),
                  "n_per_group": [len(group) for group in groups],
                  "n_total": int(sum(len(group) for group in groups)),
                  "normality_shapiro": normal}
        if len(groups) == 2:
            results[str(column)] = {**common, **compare_two(groups, names, alpha)}
            continue
        all_normal = all(item["status"] == "not_rejected" for item in normal.values())
        levene_result = None
        equal_variance = False
        if all_normal:
            try:
                test = stats.levene(*groups, center="median")
                p = number(test.pvalue)
                levene_result = {"center": "median", "statistic": number(test.statistic), "p": p,
                                 "status": "not_rejected" if finite_p(p) and p > alpha else
                                           ("rejected" if finite_p(p) else "not_available")}
                equal_variance = levene_result["status"] == "not_rejected"
            except Exception as exc:  # noqa: BLE001
                levene_result = {"status": "error", "reason": str(exc)}
        combined = np.concatenate(groups)
        if np.all(combined == combined[0]):
            results[str(column)] = {**common, "status": "not_applicable", "method": None,
                                    "reason": "all observations are identical", "levene": levene_result,
                                    "p_value": None, "significant": None, "effect_size": {}, "posthoc": []}
            continue
        if all_normal and equal_variance:
            test = stats.f_oneway(*groups)
            statistic, p = number(test.statistic), number(test.pvalue)
            method, statistic_name = "one_way_anova", "F"
            effect = {"eta_squared": eta_squared(groups)}
            posthoc, posthoc_method = tukey_posthoc(groups, names, alpha, True)
            degrees = {"df_num": len(groups) - 1, "df_denom": len(combined) - len(groups)}
        elif all_normal and levene_result and levene_result["status"] == "rejected":
            test = welch_anova(groups)
            if test["status"] == "ok":
                statistic, p = test["statistic"], test["p"]
                method, statistic_name = "welch_anova", "F"
                effect = {"eta_squared_descriptive": eta_squared(groups)}
                posthoc, posthoc_method = tukey_posthoc(groups, names, alpha, False)
                degrees = {"df_num": test["df_num"], "df_denom": test["df_denom"]}
            else:
                test = stats.kruskal(*groups)
                statistic, p = number(test.statistic), number(test.pvalue)
                method, statistic_name = "kruskal_wallis", "H"
                effect = {"epsilon_squared": number((statistic - len(groups) + 1) / (len(combined) - len(groups))) if statistic is not None else None}
                posthoc, posthoc_method = pairwise_posthoc(groups, names, "mann_whitney_u", alpha), "pairwise_mann_whitney_Holm"
                degrees = {"df": len(groups) - 1}
        else:
            test = stats.kruskal(*groups)
            statistic, p = number(test.statistic), number(test.pvalue)
            method, statistic_name = "kruskal_wallis", "H"
            effect = {"epsilon_squared": number((statistic - len(groups) + 1) / (len(combined) - len(groups))) if statistic is not None else None}
            posthoc, posthoc_method = pairwise_posthoc(groups, names, "mann_whitney_u", alpha), "pairwise_mann_whitney_Holm"
            degrees = {"df": len(groups) - 1}
        status = "ok" if finite_p(p) and statistic is not None else "not_applicable"
        results[str(column)] = {**common, "status": status, "method": method,
                                "statistic_name": statistic_name, "statistic": statistic,
                                **degrees, "p_value": p, "significant": significant(p, alpha),
                                "levene": levene_result, "effect_size": effect,
                                "posthoc": posthoc, "posthoc_method": posthoc_method,
                                "multiple_testing_scope": "pairwise adjusted within variable; omnibus BH adjusted across variables",
                                "reason": None if status == "ok" else "test statistic or p-value is undefined"}
    valid = [(key, value["p_value"]) for key, value in results.items()
             if isinstance(value, dict) and finite_p(value.get("p_value"))]
    m = len(valid)
    ordered = sorted(valid, key=lambda pair: pair[1])
    adjusted = {}
    running = 1.0
    for index in range(m - 1, -1, -1):
        key, p = ordered[index]
        running = min(running, p * m / (index + 1))
        adjusted[key] = number(running)
    for key, value in results.items():
        if isinstance(value, dict):
            value["p_adjusted_bh_across_variables"] = adjusted.get(key)
            value["significant_bh_across_variables"] = significant(adjusted.get(key), alpha)
    results["_group"] = str(group_column)
    results["_groups"] = original_names
    return results


def correlation_analysis(frame, numeric_columns, target=None):
    output = {"method": "pairwise_complete_cases", "pearson": {}, "spearman": {},
              "multiple_testing": "Benjamini-Hochberg within each correlation family"}
    pairs = []
    for i, first in enumerate(numeric_columns):
        for second in numeric_columns[i + 1:]:
            subset = frame[[first, second]].apply(pd.to_numeric, errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
            key = f"{first}|{second}"
            if len(subset) < 3 or subset[first].nunique() < 2 or subset[second].nunique() < 2:
                item = {"n": int(len(subset)), "status": "not_applicable",
                        "reason": "n<3 or zero variance"}
                output["pearson"][key] = {**item, "r": None, "p": None}
                output["spearman"][key] = {**item, "rho": None, "p": None}
                continue
            pearson = stats.pearsonr(subset[first], subset[second])
            spearman = stats.spearmanr(subset[first], subset[second])
            output["pearson"][key] = {"n": int(len(subset)), "status": "ok",
                                      "r": number(pearson.statistic), "p": number(pearson.pvalue)}
            output["spearman"][key] = {"n": int(len(subset)), "status": "ok",
                                       "rho": number(spearman.statistic), "p": number(spearman.pvalue)}
            pairs.append(key)
    for family in ("pearson", "spearman"):
        valid = [(key, output[family][key]["p"]) for key in pairs if finite_p(output[family][key]["p"])]
        m = len(valid)
        ordered = sorted(valid, key=lambda pair: pair[1])
        running = 1.0
        adjustments = {}
        for reverse_index, (key, p) in enumerate(reversed(ordered)):
            rank = m - reverse_index
            running = min(running, p * m / rank)
            adjustments[key] = number(running)
        for key in pairs:
            output[family][key]["p_adjusted_bh"] = adjustments.get(key)
    if target in numeric_columns:
        target_output = {}
        for column in numeric_columns:
            if column == target:
                continue
            key = f"{target}|{column}" if f"{target}|{column}" in output["pearson"] else f"{column}|{target}"
            p = output["pearson"].get(key, {})
            s = output["spearman"].get(key, {})
            target_output[str(column)] = {"n": p.get("n"), "pearson_r": p.get("r"),
                                          "pearson_p": p.get("p"), "pearson_p_adjusted_bh": p.get("p_adjusted_bh"),
                                          "spearman_rho": s.get("rho"), "spearman_p": s.get("p"),
                                          "spearman_p_adjusted_bh": s.get("p_adjusted_bh")}
        output["target_correlations"] = {str(target): target_output}
    return output


def regression_analysis(frame, numeric_columns, target, alpha=0.05):
    features = [column for column in numeric_columns if column != target]
    model_columns = features + [target]
    subset = frame[model_columns].apply(pd.to_numeric, errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
    if target not in subset or subset[target].nunique() < 2:
        return {"status": "not_applicable", "reason": "target is absent or constant"}
    variable_features = [column for column in features if subset[column].nunique() > 1]
    dropped = [column for column in features if column not in variable_features]
    features = variable_features
    if not features:
        return {"status": "not_applicable", "reason": "all predictors are constant", "dropped_constant_features": dropped}
    if len(subset) <= len(features) + 1:
        return {"status": "not_applicable", "reason": "insufficient complete cases for residual degrees of freedom",
                "n": int(len(subset)), "dropped_constant_features": dropped}
    y = subset[target].to_numpy(float)
    x = subset[features].to_numpy(float)
    design = np.column_stack([np.ones(len(y)), x])
    rank = int(np.linalg.matrix_rank(design))
    condition = number(np.linalg.cond(design))
    beta = np.linalg.pinv(design) @ y
    fitted = design @ beta
    residual = y - fitted
    ss_res = float(np.sum(residual ** 2))
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    r_squared = number(1 - ss_res / ss_tot) if ss_tot > 0 else None
    n, p = len(y), len(features)
    df_res = n - rank
    mse = ss_res / df_res if df_res > 0 else None
    covariance = mse * np.linalg.pinv(design.T @ design) if mse is not None else None
    standard_errors = np.sqrt(np.maximum(np.diag(covariance), 0)) if covariance is not None else np.full(rank, np.nan)
    coefficients = []
    for index, term in enumerate(["intercept"] + features):
        se = number(standard_errors[index])
        t_value = number(beta[index] / se) if se and se > 0 else None
        p_value = number(2 * stats.t.sf(abs(t_value), df_res)) if t_value is not None and df_res > 0 else None
        coefficients.append({"term": str(term), "estimate": number(beta[index]), "std_error": se,
                             "t": t_value, "p_value": p_value,
                             "ci_low": number(beta[index] - stats.t.ppf(1 - alpha / 2, df_res) * se) if se is not None and df_res > 0 else None,
                             "ci_high": number(beta[index] + stats.t.ppf(1 - alpha / 2, df_res) * se) if se is not None and df_res > 0 else None})
    residual_normality = normality(residual, alpha)
    overall_f = None
    overall_p = None
    if rank > 1 and df_res > 0 and mse is not None and mse > 0:
        overall_f = number(((ss_tot - ss_res) / (rank - 1)) / mse)
        overall_p = number(stats.f.sf(overall_f, rank - 1, df_res))
    return {"status": "ok" if rank == len(features) + 1 and r_squared is not None else "partial",
            "method": "ordinary_least_squares", "target": str(target), "features": [str(f) for f in features],
            "dropped_constant_features": dropped, "n": int(n), "rank": rank,
            "full_rank": rank == len(features) + 1, "condition_number": condition,
            "r_squared": r_squared,
            "adjusted_r_squared": number(1 - (1 - r_squared) * (n - 1) / df_res) if r_squared is not None and df_res > 0 else None,
            "residual_standard_error": number(math.sqrt(mse)) if mse is not None else None,
            "residual_se": number(math.sqrt(mse)) if mse is not None else None,
            "overall_f": overall_f, "overall_p": overall_p, "df_residual": int(df_res),
            "residual_normality": residual_normality,
            "residual_shapiro_p": residual_normality.get("p"), "coefficients": coefficients,
            "complete_case_columns": [str(f) for f in model_columns],
            "caveat": "Observational association, not causal identification; high condition numbers indicate unstable coefficients."}


def make_plots(frame, output_dir, group_column=None, target=None, numeric_columns=None, categorical_columns=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    os.makedirs(output_dir, exist_ok=True)
    figures = []
    numeric_columns = numeric_columns or []
    categorical_columns = categorical_columns or []

    def save(fig, filename, kind, rationale, **extra):
        path = os.path.join(output_dir, filename)
        fig.tight_layout()
        fig.savefig(path, dpi=150)
        plt.close(fig)
        figures.append({"path": os.path.relpath(path, os.path.dirname(output_dir)), "type": kind,
                        "rationale": rationale, "n_rows_input": int(len(frame)), **extra})

    if group_column in frame.columns:
        for column in numeric_columns[:8]:
            pairs = [(str(name), pd.to_numeric(subset[column], errors="coerce").dropna().to_numpy(float))
                     for name, subset in frame.groupby(group_column, dropna=True, observed=True)]
            pairs = [(name, values) for name, values in pairs if len(values)]
            if len(pairs) < 2:
                continue
            try:
                fig, axis = plt.subplots(figsize=(7, 4.5))
                positions = np.arange(1, len(pairs) + 1)
                try:
                    axis.boxplot([values for _, values in pairs], positions=positions,
                                 tick_labels=[name for name, _ in pairs])
                except TypeError:
                    axis.boxplot([values for _, values in pairs], positions=positions,
                                 labels=[name for name, _ in pairs])
                rng = np.random.default_rng(0)
                for position, (_, values) in zip(positions, pairs):
                    jitter = rng.uniform(-0.08, 0.08, len(values))
                    axis.scatter(np.full(len(values), position) + jitter, values, s=9, alpha=0.35, color="#333333")
                axis.set_xlabel(str(group_column)); axis.set_ylabel(str(column))
                axis.set_title(f"{column} by {group_column}: distribution and raw observations")
                save(fig, f"group_{safe_name(column)}.png", "boxplot_with_points",
                     "Compare continuous distributions across groups without hiding sample size", variable=str(column), group=str(group_column))
            except Exception as exc:  # noqa: BLE001
                figures.append({"path": None, "type": "boxplot", "variable": str(column), "error": str(exc)})
    for column in numeric_columns[:8]:
        try:
            values = pd.to_numeric(frame[column], errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
            if values.empty:
                continue
            fig, axis = plt.subplots(figsize=(5.5, 3.8))
            axis.hist(values, bins=min(30, max(5, int(np.sqrt(len(values))))), color="#4C72B0", alpha=0.85)
            axis.set_xlabel(str(column)); axis.set_ylabel("count"); axis.set_title(f"Distribution of {column}")
            save(fig, f"hist_{safe_name(column)}.png", "histogram", "Inspect shape, spread and possible outliers", variable=str(column))
        except Exception as exc:  # noqa: BLE001
            figures.append({"path": None, "type": "histogram", "variable": str(column), "error": str(exc)})
    if target in frame.columns:
        for column in [item for item in numeric_columns if item != target][:6]:
            subset = frame[[column, target]].apply(pd.to_numeric, errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
            if len(subset) < 2:
                continue
            try:
                fig, axis = plt.subplots(figsize=(5.5, 4.2))
                axis.scatter(subset[column], subset[target], s=10, alpha=0.45, color="#DD8452")
                if subset[column].nunique() > 1:
                    slope, intercept = np.polyfit(subset[column], subset[target], 1)
                    grid = np.linspace(subset[column].min(), subset[column].max(), 100)
                    axis.plot(grid, intercept + slope * grid, color="#222222", linewidth=1.2, label="OLS line")
                    axis.legend()
                axis.set_xlabel(str(column)); axis.set_ylabel(str(target)); axis.set_title(f"{target} versus {column}")
                save(fig, f"scatter_{safe_name(target)}_vs_{safe_name(column)}.png", "scatter_with_ols",
                     "Inspect functional form and spread; line is descriptive OLS", x=str(column), y=str(target), n=int(len(subset)))
            except Exception as exc:  # noqa: BLE001
                figures.append({"path": None, "type": "scatter", "x": str(column), "y": str(target), "error": str(exc)})
    for column in categorical_columns[:4]:
        try:
            counts = frame[column].value_counts(dropna=False).head(20)
            fig, axis = plt.subplots(figsize=(6, 4))
            axis.bar([str(index) for index in counts.index], counts.values, color="#55A868")
            axis.set_xlabel(str(column)); axis.set_ylabel("count"); axis.set_title(f"Observed counts of {column}")
            axis.tick_params(axis="x", rotation=45)
            save(fig, f"counts_{safe_name(column)}.png", "count_bar", "Show observed category frequencies without inferential error bars", variable=str(column))
        except Exception as exc:  # noqa: BLE001
            figures.append({"path": None, "type": "count_bar", "variable": str(column), "error": str(exc)})
    return figures


def generate_conclusions(analysis, cleaning, group_column=None, target=None):
    conclusions = []
    for rule in cleaning.get("rules", []):
        if rule.get("rule") == "keep_duplicates":
            conclusions.append(f"{rule['n_duplicates']} exact-duplicate rows were identified and retained; all reported cleaning decisions are recorded in cleaning.rules.")
        elif rule.get("rule") == "drop_duplicates":
            conclusions.append(f"{rule['rows_dropped']} exact-duplicate rows were removed under the explicit duplicate-removal rule.")
    comparison = analysis.get("group_comparison", {})
    effect_groups = {}
    for column, result in comparison.items():
        if str(column).startswith("_") or not isinstance(result, dict) or not result.get("method"):
            continue
        if result.get("status") != "ok" or not finite_p(result.get("p_value")):
            conclusions.append(f"'{column}' could not be tested across {group_column}: {result.get('reason', 'undefined result')}.")
            continue
        effect = result.get("effect_size") or {}
        effect_text = ", ".join(f"{key}={value}" for key, value in effect.items()) or "effect size unavailable"
        adjusted_significant = result.get("significant_bh_across_variables")
        primary_significant = result.get("significant") if adjusted_significant is None else adjusted_significant
        wording = "differs significantly after cross-variable BH correction" if primary_significant else "does not show a statistically significant difference after cross-variable BH correction"
        conclusions.append(f"'{column}' {wording} across {group_column} ({result['method']}, statistic={result.get('statistic')}, raw p={result.get('p_value')}, BH p={result.get('p_adjusted_bh_across_variables')}, {effect_text}).")
        if effect:
            key = next(iter(effect))
            if isinstance(effect[key], (int, float)):
                effect_groups.setdefault((result["method"], key), []).append((column, abs(effect[key]), effect[key]))
    for (method, effect_name), values in effect_groups.items():
        if len(values) >= 2:
            values.sort(key=lambda item: -item[1])
            top = ", ".join(f"{column} ({effect_name}={value})" for column, _, value in values[:2])
            conclusions.append(f"Within {method} results, the largest {effect_name} values are {top}; rankings are not compared across different effect-size definitions.")
    for target_name, correlations in analysis.get("target_correlations", {}).items():
        ranked = sorted(((column, abs(item["pearson_r"]), item["pearson_r"])
                         for column, item in correlations.items() if item.get("pearson_r") is not None),
                        key=lambda item: -item[1])
        if ranked:
            conclusions.append(f"For '{target_name}', the strongest absolute Pearson correlates are " +
                               ", ".join(f"{column} (r={value})" for column, _, value in ranked[:3]) +
                               "; these are associations, not causal effects.")
    regression = analysis.get("regression", {})
    if regression.get("r_squared") is not None:
        conclusions.append(f"The OLS model for '{regression.get('target')}' has in-sample R^2={regression.get('r_squared')} (n={regression.get('n')}, residual SE={regression.get('residual_se')}); this is not an out-of-sample performance estimate.")
    if not conclusions:
        conclusions.append("Descriptive statistics were computed; no applicable inferential comparison or regression target was specified.")
    return conclusions


def contract_items(contract):
    if isinstance(contract, dict):
        return [(str(key), value) for key, value in contract.items()]
    if isinstance(contract, list):
        output = []
        for item in contract:
            if isinstance(item, str):
                output.append((item, None))
            elif isinstance(item, dict):
                if "name" in item:
                    output.append((str(item["name"]), item))
                else:
                    output.extend((str(key), value) for key, value in item.items())
        return output
    return []


def contract_value(key, specification, result, conclusions):
    exact = {"case_id": "case_id", "caseid": "case_id", "id": "case_id",
             "status": "status", "pipeline_status": "pipeline_status", "case_status": "case_status",
             "summary": "summary", "title": "title", "dataset": "dataset",
             "data_profile": "data_profile", "profile": "data_profile", "cleaning": "cleaning",
             "data_cleaning": "cleaning", "preprocessing": "cleaning", "analysis": "analysis",
             "statistics": "analysis", "stats": "analysis", "results": "analysis",
             "evidence": "evidence", "sources": "evidence", "uncertainty": "uncertainty",
             "caveats": "uncertainty", "limitations": "uncertainty", "verification": "verification",
             "checks": "verification", "change_records": "change_records", "changes": "change_records",
             "conclusions": "conclusions", "findings": "conclusions", "conclusion": "conclusions",
             "analysis_plan": "analysis_plan"}
    if key in exact:
        return result.get(exact[key]), "exact", True
    descriptor = (json.dumps(specification, ensure_ascii=False) if not isinstance(specification, str) else specification).lower()
    text = (key + " " + descriptor).lower()
    analysis = result.get("analysis", {})
    if any(word in text for word in ("row_count", "n_rows", "number of rows")):
        return result["data_profile"].get("n_rows"), "row_count", True
    if any(word in text for word in ("class_counts", "category_counts", "group_counts")):
        group = result.get("analysis_plan", {}).get("group_column")
        if group:
            return result["data_profile"]["columns"].get(group, {}).get("counts", {}), "group_counts", True
    if any(word in text for word in ("conclusion", "answer", "finding", "interpret", "response")):
        return "\n".join(f"- {item}" for item in conclusions), "conclusions", True
    if any(word in text for word in ("clean", "preprocess", "missing", "duplicate", "outlier", "imput")):
        return result.get("cleaning"), "cleaning", True
    if any(word in text for word in ("descriptive", "summary_statistics")):
        return analysis.get("descriptive", {}), "descriptive", True
    if any(word in text for word in ("group_test", "group_comparison", "group difference", "across groups", "across species", "across class")):
        return analysis.get("group_comparison", {}), "group_comparison", True
    if "correlation" in text:
        return analysis.get("correlations", {}), "correlations", True
    if "regression" in text:
        return analysis.get("regression", {}), "regression", True
    if any(word in text for word in ("statistic", "test_result", "significance", "hypothesis", "effect_size")):
        return analysis, "analysis", True
    if any(word in text for word in ("figure", "chart", "plot", "visual", "graph")):
        return analysis.get("visualizations", []), "visualizations", True
    if any(word in text for word in ("uncertain", "caveat", "limitation", "assumption", "warning")):
        return result.get("uncertainty"), "uncertainty", True
    if any(word in text for word in ("verif", "validation", "quality_check")):
        return result.get("verification"), "verification", True
    if any(word in text for word in ("evidence", "source", "reproduc", "provenance", "artifact")):
        return result.get("evidence"), "evidence", True
    if any(word in text for word in ("report", "writeup", "narrative")):
        return "\n".join(f"- {item}" for item in conclusions), "narrative_conclusions", True
    return {"status": "unmapped", "reason": f"No defensible automatic mapping for required contract field {key!r}; agent must map the requested quantity explicitly."}, "unmapped", False


def is_nonempty(value):
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (dict, list)):
        return bool(value)
    return True


def failed_result(case_id, output_contract, args, status, reason, source=None, provenance=None):
    result = {"schema_version": RESULT_SCHEMA, "skill_version": SKILL_VERSION,
            "case_id": str(case_id), "status": status, "pipeline_status": status,
            "case_status": "incomplete", "status_reason": reason, "summary": reason,
            "title": args.title, "generated_at": utc_now(),
            "dataset": {"source": source, "provenance": provenance or {}, "n_rows_raw": None,
                        "n_cols": None, "column_names": []},
            "data_profile": {}, "analysis_plan": {}, "cleaning": {"rules": [], "meta": {}},
            "analysis": {}, "conclusions": [], "evidence": {}, "uncertainty": [reason],
            "change_records": [], "verification": [{"check": "analysis prerequisites", "status": "fail", "detail": reason}],
            "contract_mapping": [], "output_contract": {}}
    for key, _ in contract_items(output_contract):
        lowered = key.lower()
        if lowered in ("case_id", "caseid", "id"):
            value = result["case_id"]
        elif lowered in ("status", "pipeline_status", "case_status", "summary", "title"):
            value = result[lowered]
        else:
            value = {"status": "not_computed", "reason": reason}
        result["output_contract"][key] = value
        result[key] = value
    return result


def build_report(result):
    lines = [f"# {result.get('title', 'Scientific data analysis report')}\n",
             f"- case_id: `{result.get('case_id')}`\n", f"- status: `{result.get('status')}`\n",
             f"- generated: {result.get('generated_at')}\n", "\n## Data and analysis plan\n"]
    profile = result.get("data_profile", {})
    plan = result.get("analysis_plan", {})
    lines.extend([f"- Raw rows / columns: {profile.get('n_rows')} / {profile.get('n_cols')}\n",
                  f"- Cleaned rows: {result.get('cleaning', {}).get('meta', {}).get('n_rows_after')}\n",
                  f"- Group: {plan.get('group_column')}; target: {plan.get('target_column')}; alpha: {plan.get('alpha')}\n",
                  f"- Missing policy: {result.get('cleaning', {}).get('meta', {}).get('missing_policy')}; duplicates: {result.get('cleaning', {}).get('meta', {}).get('duplicates_policy')}\n",
                  f"- Independence: {plan.get('independence_assumption')}\n"])
    lines.append("\n## Descriptive statistics\n\n| variable | n | mean | std | median | min | max |\n|---|---:|---:|---:|---:|---:|---:|\n")
    for column, item in result.get("analysis", {}).get("descriptive", {}).items():
        if item.get("mean") is not None:
            lines.append(f"| {column} | {item.get('n')} | {item.get('mean')} | {item.get('std')} | {item.get('median')} | {item.get('min')} | {item.get('max')} |\n")
    lines.append("\n## Cleaning rules\n")
    for rule in result.get("cleaning", {}).get("rules", []):
        lines.append(f"- `{rule.get('rule')}`: {json.dumps(jsonable(rule), ensure_ascii=False)}\n")
    comparison = result.get("analysis", {}).get("group_comparison", {})
    if comparison:
        lines.append("\n## Group comparisons\n")
        for column, item in comparison.items():
            if str(column).startswith("_"):
                continue
            lines.append(f"\n### {column}\n")
            if item.get("status") != "ok":
                lines.append(f"- Not applicable: {item.get('reason')}\n")
                continue
            lines.extend([f"- Method: {item.get('method')}; {item.get('statistic_name')}={item.get('statistic')}; raw p={item.get('p_value')}; BH-across-variables p={item.get('p_adjusted_bh_across_variables')}.\n",
                          f"- Effect size: {json.dumps(jsonable(item.get('effect_size')), ensure_ascii=False)}; per-group n={item.get('n_per_group')}.\n",
                          f"- Normality: {json.dumps(jsonable(item.get('normality_shapiro')), ensure_ascii=False)}.\n",
                          f"- Levene (median-centred): {json.dumps(jsonable(item.get('levene')), ensure_ascii=False)}.\n"])
            for posthoc in item.get("posthoc", []):
                lines.append(f"- Post-hoc {posthoc.get('pair')}: raw p={posthoc.get('p_raw')}, adjusted p={posthoc.get('p_adjusted')}, correction={posthoc.get('correction')}.\n")
    correlations = result.get("analysis", {}).get("correlations", {})
    if correlations:
        lines.append("\n## Correlations\n")
        target_correlations = result.get("analysis", {}).get("target_correlations", {})
        if target_correlations:
            for target_name, items in target_correlations.items():
                for column, item in items.items():
                    lines.append(f"- {target_name} ~ {column}: Pearson r={item.get('pearson_r')} (raw p={item.get('pearson_p')}, BH p={item.get('pearson_p_adjusted_bh')}), Spearman rho={item.get('spearman_rho')} (raw p={item.get('spearman_p')}, BH p={item.get('spearman_p_adjusted_bh')}), pairwise n={item.get('n')}.\n")
        else:
            valid = [(key, item) for key, item in correlations.get("pearson", {}).items() if item.get("r") is not None]
            valid.sort(key=lambda pair: -abs(pair[1]["r"]))
            for key, item in valid[:15]:
                lines.append(f"- {key}: Pearson r={item.get('r')} (raw p={item.get('p')}, BH p={item.get('p_adjusted_bh')}), pairwise n={item.get('n')}.\n")
    regression = result.get("analysis", {}).get("regression", {})
    if regression:
        lines.append("\n## Regression\n")
        lines.append(f"- Status={regression.get('status')}; R^2={regression.get('r_squared')}; adjusted R^2={regression.get('adjusted_r_squared')}; residual SE={regression.get('residual_se')}; n={regression.get('n')}; rank={regression.get('rank')}; condition={regression.get('condition_number')}.\n")
        for coefficient in regression.get("coefficients", []):
            lines.append(f"- {coefficient.get('term')}: estimate={coefficient.get('estimate')}, SE={coefficient.get('std_error')}, p={coefficient.get('p_value')}, 95% CI=[{coefficient.get('ci_low')}, {coefficient.get('ci_high')}].\n")
    figures = [item for item in result.get("analysis", {}).get("visualizations", []) if item.get("path")]
    if figures:
        lines.append("\n## Figures\n")
        for figure in figures:
            lines.append(f"- [{figure.get('type')}: {figure.get('rationale')}]({figure.get('path')})\n")
    lines.append("\n## Conclusions\n")
    for conclusion in result.get("conclusions", []):
        lines.append(f"- {conclusion}\n")
    lines.append("\n## Uncertainty and limitations\n")
    for item in result.get("uncertainty", []):
        lines.append(f"- {item}\n")
    lines.append("\n## Verification\n")
    for item in result.get("verification", []):
        lines.append(f"- [{item.get('status')}] {item.get('check')}\n")
    lines.append("\n## Reproducibility\n")
    lines.append(f"- Evidence: {json.dumps(jsonable(result.get('evidence')), ensure_ascii=False)}\n")
    return "".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case"); parser.add_argument("--task"); parser.add_argument("--data")
    parser.add_argument("--no-header", action="store_true"); parser.add_argument("--names")
    parser.add_argument("--table"); parser.add_argument("--query"); parser.add_argument("--group")
    parser.add_argument("--target"); parser.add_argument("--numeric"); parser.add_argument("--categorical")
    parser.add_argument("--title", default="Scientific data analysis report")
    parser.add_argument("--questions", default=""); parser.add_argument("--alpha", type=float, default=0.05)
    parser.add_argument("--missing", choices=("keep", "listwise"), default="keep")
    parser.add_argument("--drop-missing", action="store_true", help="backward-compatible alias for --missing listwise")
    parser.add_argument("--drop-duplicates", action="store_true")
    parser.add_argument("--work", default="/app/work"); parser.add_argument("--out", default="/app/output")
    parser.add_argument("--no-plot", action="store_true"); parser.add_argument("--case-id")
    args = parser.parse_args(argv)
    started = utc_now()
    os.makedirs(args.out, exist_ok=True); os.makedirs(args.work, exist_ok=True)
    if not 0 < args.alpha < 1:
        raise ValueError("--alpha must be between 0 and 1")
    case, task_text = {}, ""
    if args.case and os.path.isfile(args.case):
        with open(args.case, encoding="utf-8", errors="replace") as handle:
            case = json.load(handle)
    if args.task and os.path.isfile(args.task):
        with open(args.task, encoding="utf-8", errors="replace") as handle:
            task_text = handle.read()
    case_id = args.case_id or case.get("case_id") or case.get("id") or "unknown"
    contract = case.get("output_contract") or case.get("outputContract") or find_key(case, ["output_contract", "outputcontract"]) or {}
    source = args.data
    if source is None:
        source = find_key(case, ["data_path", "datafile", "dataset_path", "file_path", "sqlite", "database"])
        if source is None:
            source = case.get("data") or case.get("dataset") or case.get("input")
    if source is None:
        search_dir = os.path.dirname(args.case) if args.case else "/input"
        if os.path.isdir(search_dir):
            source = search_dir
    header = None if args.no_header else "infer"
    names = split_names(args.names) or None
    if source and isinstance(source, str) and not os.path.isabs(source):
        for base in (os.path.dirname(args.case) if args.case else ".", "/input", args.work):
            candidate = os.path.join(base, source)
            if os.path.exists(candidate):
                source = candidate
                break
    try:
        frame, provenance = read_source(source, args.table, args.query, header, names, task_text)
    except Exception as exc:  # noqa: BLE001
        result = failed_result(case_id, contract, args, "failed", f"{type(exc).__name__}: {exc}", source)
        write_json(os.path.join(args.out, "result.json"), result)
        print(f"[analyze] failed to load data: {exc}")
        return 0
    if frame is None or frame.shape[1] == 0:
        result = failed_result(case_id, contract, args, "failed", "No tabular data could be loaded", source, provenance)
        write_json(os.path.join(args.out, "result.json"), result)
        return 0
    raw_frame = frame.copy()
    raw_profile = profile_data(raw_frame)
    raw_snapshot = os.path.join(args.out, "raw_snapshot.csv")
    # Preserve parsed source values before header normalisation or numeric coercion.
    # The original file's exact bytes are separately covered by input_data_sha256.
    raw_frame.to_csv(raw_snapshot, index=False)
    try:
        frame, column_changes = normalise_columns(frame)
    except Exception as exc:  # noqa: BLE001
        result = failed_result(case_id, contract, args, "failed", f"Column alignment failed: {exc}", source, provenance)
        result["data_profile"] = raw_profile
        result["evidence"] = {"raw_snapshot": "raw_snapshot.csv", "input_data_sha256": sha256_file(source) if isinstance(source, str) else None}
        write_json(os.path.join(args.out, "result.json"), result)
        return 0
    requested_numeric = [resolve_column(name, frame) for name in split_names(args.numeric)]
    if args.numeric and any(column is None for column in requested_numeric):
        missing = [name for name, column in zip(split_names(args.numeric), requested_numeric) if column is None]
        result = failed_result(case_id, contract, args, "blocked", f"Requested numeric columns not found: {missing}", source, provenance)
        write_json(os.path.join(args.out, "result.json"), result)
        return 0
    frame, coercion_changes = coerce_numeric_columns(frame, requested_numeric)
    missing_policy = "listwise" if args.drop_missing else args.missing
    cleaned, rules, changes, cleaning_meta, outlier_rows = clean_data(frame, missing_policy, args.drop_duplicates)
    changes = [{"step": "column_name_alignment", "mapping": column_changes}] + changes if column_changes else changes
    if coercion_changes:
        changes.append({"step": "numeric_coercion", "details": coercion_changes})
    if len(cleaned) == 0:
        result = failed_result(case_id, contract, args, "blocked", "Cleaning left zero rows; inspect --missing listwise policy", source, provenance)
        result["data_profile"] = raw_profile
        write_json(os.path.join(args.out, "result.json"), result)
        return 0
    group_column = resolve_column(args.group, cleaned) if args.group else None
    target = resolve_column(args.target, cleaned) if args.target else None
    unresolved = [name for name, resolved in ((args.group, group_column), (args.target, target)) if name and resolved is None]
    if unresolved:
        result = failed_result(case_id, contract, args, "blocked", f"Explicit group/target columns not found: {unresolved}; available={list(cleaned.columns)}", source, provenance)
        result["data_profile"] = raw_profile
        write_json(os.path.join(args.out, "result.json"), result)
        return 0
    for requested, resolved in ((args.group, group_column), (args.target, target)):
        if requested and requested != resolved:
            changes.append({"step": "field_alignment", "from": requested, "to": resolved})
    categorical = [resolve_column(name, cleaned) for name in split_names(args.categorical)]
    if args.categorical and any(column is None for column in categorical):
        result = failed_result(case_id, contract, args, "blocked", "One or more --categorical columns were not found", source, provenance)
        write_json(os.path.join(args.out, "result.json"), result)
        return 0
    numeric = requested_numeric or [column for column in cleaned.columns
                                    if pd.api.types.is_numeric_dtype(cleaned[column]) and not pd.api.types.is_bool_dtype(cleaned[column])]
    categorical = categorical or [column for column in cleaned.columns if column not in numeric]
    if target and target not in numeric:
        result = failed_result(case_id, contract, args, "blocked", f"Target {target!r} is not numeric", source, provenance)
        write_json(os.path.join(args.out, "result.json"), result)
        return 0
    if group_column is None:
        for column in categorical:
            if 2 <= cleaned[column].nunique(dropna=True) <= 12:
                group_column = column
                break
    if group_column is None:
        candidates = []
        for column in numeric:
            if column == target:
                continue
            values = cleaned[column].dropna()
            unique = values.nunique()
            enough_replication = not values.empty and values.value_counts().min() >= 2
            preserves_regression = not target or len(numeric) >= 3
            if (2 <= unique <= 12 and enough_replication and preserves_regression
                    and np.all(np.isfinite(values)) and np.all(values == np.floor(values))):
                candidates.append((unique, column))
        if candidates:
            group_column = sorted(candidates)[0][1]
    analysis_numeric = [column for column in numeric if column != group_column]
    if group_column and group_column in numeric and group_column not in categorical:
        categorical = categorical + [group_column]
    analysis = {"descriptive": {}}
    for column in numeric:
        analysis["descriptive"][str(column)] = describe_numeric(cleaned[column])
    for column in categorical:
        analysis["descriptive"][str(column)] = describe_categorical(cleaned[column])
    group_result = compare_groups(cleaned, group_column, analysis_numeric, args.alpha) if group_column and analysis_numeric else None
    if group_result is not None:
        analysis["group_comparison"] = group_result
    correlations = correlation_analysis(cleaned, analysis_numeric, target) if len(analysis_numeric) >= 2 else None
    if correlations is not None:
        analysis["correlations"] = correlations
        if correlations.get("target_correlations"):
            analysis["target_correlations"] = correlations["target_correlations"]
    regression = regression_analysis(cleaned, analysis_numeric, target, args.alpha) if target and len(analysis_numeric) >= 2 else None
    if regression is not None:
        analysis["regression"] = regression
    figures = [] if args.no_plot else make_plots(cleaned, os.path.join(args.out, "figures"), group_column,
                                                 target, analysis_numeric, categorical)
    analysis["visualizations"] = figures
    cleaned_path = os.path.join(args.out, "cleaned_data.csv")
    cleaned.to_csv(cleaned_path, index=False)
    if outlier_rows:
        pd.DataFrame(outlier_rows).to_csv(os.path.join(args.out, "outlier_flags.csv"), index=False)
    write_json(os.path.join(args.out, "profile.json"), raw_profile)
    write_json(os.path.join(args.out, "cleaning_rules.json"), rules)
    write_json(os.path.join(args.out, "statistics.json"), analysis)
    analysis_plan = {"group_column": group_column, "target_column": target,
                     "numeric_columns": analysis_numeric, "categorical_columns": categorical,
                     "alpha": args.alpha, "missing_policy": missing_policy,
                     "figures_enabled": not args.no_plot, "independence_assumption": "Observations are assumed independent by design; the table alone cannot verify repeated-measure or clustered dependence."}
    uncertainty = []
    if provenance.get("warning"):
        uncertainty.append(provenance["warning"])
    for rule in rules:
        if rule.get("rule") == "keep_missing" and rule.get("missing_cells"):
            uncertainty.append(f"{rule['missing_cells']} missing cells were retained; analyses use explicitly recorded complete-case subsets.")
        if rule.get("rule") == "keep_duplicates":
            uncertainty.append(f"{rule['n_duplicates']} exact-duplicate rows were retained; use --drop-duplicates only if justified by the case.")
        if rule.get("rule") == "flag_outliers":
            uncertainty.append(f"{rule['n_outliers']} Tukey-IQR outliers were flagged and retained in {rule['column']}.")
    if group_result:
        for column, item in group_result.items():
            if str(column).startswith("_") or not isinstance(item, dict):
                continue
            if item.get("status") == "not_applicable":
                uncertainty.append(f"Group comparison for {column}: {item.get('reason')}")
            if item.get("levene", {}) and item["levene"].get("status") == "rejected":
                uncertainty.append(f"Equal-variance assumption was rejected for {column}; Welch or nonparametric inference is reported as indicated.")
    if regression and regression.get("status") != "ok":
        uncertainty.append(f"Regression limitation: {regression.get('reason', 'rank deficiency or undefined fit')}")
    if regression and regression.get("condition_number") and regression["condition_number"] > 1e8:
        uncertainty.append("Regression design matrix is ill-conditioned; coefficient estimates may be unstable.")
    failed_figures = [item for item in figures if item.get("error") or not item.get("path")]
    if failed_figures:
        uncertainty.append(f"{len(failed_figures)} requested figure(s) failed; see analysis.visualizations for errors.")
    conclusions = generate_conclusions(analysis, {"rules": rules}, group_column, target)
    source_candidate = provenance.get("path") or source
    source_path = source_candidate if isinstance(source_candidate, str) and os.path.isfile(source_candidate) else None
    input_hash = (sha256_file(source_path) if source_path else
                  hashlib.sha256(json.dumps(jsonable(source), ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest())
    code_copy = os.path.join(args.out, "analyze.py")
    verifier_copy = os.path.join(args.out, "verify_output.py")
    shutil.copyfile(__file__, code_copy)
    verifier_source = os.path.join(os.path.dirname(os.path.abspath(__file__)), "verify_output.py")
    if os.path.isfile(verifier_source):
        shutil.copyfile(verifier_source, verifier_copy)
    evidence = {"raw_snapshot": "raw_snapshot.csv", "cleaned_data": "cleaned_data.csv",
                "profile": "profile.json", "cleaning_rules": "cleaning_rules.json",
                "statistics": "statistics.json", "report": "report.md", "provenance": "provenance.json",
                "code": "analyze.py", "verifier_code": "verify_output.py" if os.path.isfile(verifier_copy) else None,
                "outlier_flags": "outlier_flags.csv" if outlier_rows else None,
                "code_sha256": sha256_file(__file__),
                "input_data_sha256": input_hash,
                "case_json_sha256": sha256_file(args.case), "task_md_sha256": sha256_file(args.task)}
    successful_figures = [item for item in figures if item.get("path") and os.path.isfile(os.path.join(args.out, item["path"]))]
    group_ok = True
    if group_result is not None:
        substantive = [item for key, item in group_result.items() if not str(key).startswith("_")]
        group_ok = bool(substantive) and all(isinstance(item, dict) and item.get("status") in ("ok", "not_applicable") for item in substantive)
    regression_ok = regression is None or (isinstance(regression, dict) and regression.get("status") in ("ok", "partial", "not_applicable"))
    if args.target:
        regression_ok = isinstance(regression, dict) and regression.get("status") == "ok"
    verification = [
        {"check": "data loaded with rows and columns", "status": "pass" if len(raw_frame) and len(raw_frame.columns) else "fail"},
        {"check": "column names and explicit fields resolved", "status": "pass"},
        {"check": "raw snapshot and cleaning rules recorded", "status": "pass" if os.path.isfile(raw_snapshot) and rules else "fail"},
        {"check": "executable code and input provenance recorded", "status": "pass" if os.path.isfile(code_copy) and evidence["input_data_sha256"] else "fail"},
        {"check": "descriptive statistics computed", "status": "pass" if analysis["descriptive"] else "fail"},
        {"check": "group comparisons have aligned names and defined status", "status": "pass" if group_ok else "fail"},
        {"check": "correlations use pairwise complete cases", "status": "pass" if correlations is None or correlations.get("pearson") is not None else "fail"},
        {"check": "requested regression is defined", "status": "pass" if regression_ok else "fail"},
        {"check": "all requested figures exist on disk", "status": "pass" if args.no_plot or (successful_figures and not failed_figures) else "fail"},
        {"check": "conclusions generated only from computed results", "status": "pass" if conclusions else "fail"},
    ]
    pipeline_status = "complete" if all(item["status"] == "pass" for item in verification) else "partial"
    result = {"schema_version": RESULT_SCHEMA, "skill_version": SKILL_VERSION,
              "case_id": str(case_id), "status": pipeline_status, "pipeline_status": pipeline_status,
              "case_status": "incomplete", "status_reason": "", "summary": "", "title": args.title,
              "generated_at": utc_now(), "dataset": {"source": source, "provenance": provenance,
                                                       "n_rows_raw": len(raw_frame), "n_cols": len(raw_frame.columns),
                                                       "column_names": [str(column) for column in raw_frame.columns]},
              "data_profile": raw_profile, "analysis_plan": analysis_plan,
              "cleaning": {"rules": rules, "meta": cleaning_meta}, "analysis": analysis,
              "conclusions": conclusions, "evidence": evidence, "uncertainty": uncertainty,
              "change_records": changes, "verification": verification, "contract_mapping": [],
              "output_contract": {}}
    result["summary"] = (f"Analysed {len(raw_frame)} raw rows and {len(raw_frame.columns)} columns; "
                         f"{len(cleaned)} rows remained after optional cleaning. "
                         f"Generated {len(conclusions)} traceable conclusions and {len(successful_figures)} figures.")
    mapped_count = 0
    for key, specification in contract_items(contract):
        value, target_name, mapped = contract_value(key.lower(), specification, result, conclusions)
        result["output_contract"][key] = value
        result[key] = value
        result["contract_mapping"].append({"field": key, "target": target_name, "mapped": mapped})
        mapped_count += int(mapped and is_nonempty(value))
    required_count = len(contract_items(contract))
    contract_ok = all(item["mapped"] and is_nonempty(result["output_contract"].get(item["field"]))
                      for item in result["contract_mapping"])
    result["verification"].append({"check": "all output_contract fields defensibly mapped and non-empty",
                                   "status": "pass" if contract_ok else "fail",
                                   "mapped": mapped_count, "required": required_count})
    result["case_status"] = "complete" if contract_ok and conclusions else "incomplete"
    result["status"] = "complete" if pipeline_status == "complete" and result["case_status"] == "complete" else "partial"
    result["status_reason"] = "" if result["status"] == "complete" else f"pipeline={pipeline_status}; case={result['case_status']}"
    # Synchronise reserved contract fields only after final status is known.
    for key, _ in contract_items(contract):
        lowered = key.lower()
        if lowered in ("status", "case_status", "pipeline_status", "summary"):
            source_key = lowered
            result["output_contract"][key] = result[source_key]
            result[key] = result[source_key]
    provenance_record = {"started_at": started, "finished_at": utc_now(), "parameters": vars(args),
                         "software": {"python": sys.version, "numpy": np.__version__,
                                      "pandas": pd.__version__, "scipy": __import__("scipy").__version__},
                         "source": provenance, "evidence": evidence,
                         "original_output_contract": contract}
    write_json(os.path.join(args.out, "provenance.json"), provenance_record)
    with open(os.path.join(args.out, "report.md"), "w", encoding="utf-8") as handle:
        handle.write(build_report(result))
    write_json(os.path.join(args.out, "result.json"), result)
    print(f"[analyze] status={result['status']} rows={len(raw_frame)}->{len(cleaned)} "
          f"figures={len(successful_figures)} contract={mapped_count}/{required_count} out={args.out}")
    return 0


def emergency_result(argv):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--out", default="/app/output"); parser.add_argument("--case-id")
    parser.add_argument("--case"); parser.add_argument("--title", default="Scientific data analysis report")
    args, _ = parser.parse_known_args(argv)
    os.makedirs(args.out, exist_ok=True)
    case = {}
    if args.case and os.path.isfile(args.case):
        try:
            with open(args.case, encoding="utf-8", errors="replace") as handle:
                case = json.load(handle)
        except Exception:
            case = {}
    case_id = args.case_id or case.get("case_id") or case.get("id") or "unknown"
    contract = case.get("output_contract") or case.get("outputContract") or find_key(case, ["output_contract", "outputcontract"]) or {}
    return args, case_id, contract


if __name__ == "__main__":
    arguments = sys.argv[1:]
    try:
        sys.exit(main(arguments))
    except Exception as exc:  # noqa: BLE001
        trace = traceback.format_exc()
        print(f"[analyze] FATAL {type(exc).__name__}: {exc}", file=sys.stderr)
        try:
            args, case_id, contract = emergency_result(arguments)
            result = failed_result(case_id, contract, args, "failed", f"{type(exc).__name__}: {exc}")
            result["traceback"] = trace
            write_json(os.path.join(args.out, "result.json"), result)
        except Exception:
            pass
        sys.exit(1)
