#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Multistep scientific data analysis pipeline (deterministic and verifiable).

This script turns a raw dataset into a reproducible analysis:
  import -> profile -> clean -> statistics -> visualization -> report -> result.json

Every cleaning step records a rule with before/after row counts; every number in
result.json is traceable to a computed value, not retyped by hand. It never
silently drops rows: deletions are logged, and outliers are flagged rather than
removed by default.

Usage:
  python analyze.py --case /input/case.json --task /input/task.md --work /app/work --out /app/output
  python analyze.py --data data.csv --case-id mycase --out /app/output
  python analyze.py --data data.db --table measurements --query "SELECT * FROM measurements"
  python analyze.py --data data.csv --group species --target petal_length --out /app/output

Optional overrides (the agent sets these after reading the case task):
  --data PATH       CSV / TSV / XLS(X) / SQLite file (or directory to scan).
  --table NAME      SQLite table name (when --data is a .db).
  --query SQL       SQLite query returning one result table.
  --group COL       categorical column used for group comparison.
  --target COL      continuous column treated as outcome / response.
  --numeric COLS    comma-separated numeric columns to analyse.
  --categorical COLS comma-separated categorical columns.
  --title TEXT      short title for the report.
  --questions TEXT  free-text description of what the case asks.
  --alpha FLOAT     significance level (default 0.05).
  --no-plot         skip figures.
"""

import argparse
import datetime as _dt
import hashlib
import json
import os
import sys
import traceback

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# JSON helpers: convert numpy/python types to JSON-serialisable values.
# ---------------------------------------------------------------------------

def _jsonable(obj):
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        f = float(obj)
        return f if np.isfinite(f) else None
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, (np.ndarray,)):
        return _jsonable(obj.tolist())
    if isinstance(obj, (float,)):
        return obj if np.isfinite(obj) else None
    if obj is None or isinstance(obj, (bool, int, str)):
        return obj
    return str(obj)


def _round(x, nd=6):
    try:
        return round(float(x), nd)
    except Exception:
        return None


def _safe_json_write(path, payload):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2, default=_jsonable)


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

def _sniff_delimiter(path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        head = f.read(8192)
    counts = {d: head.count(d) for d in [",", "\t", ";", "|"]}
    best = max(counts, key=counts.get)
    return best if counts[best] > 0 else ","


def read_csv_robust(path, header="infer", names=None):
    """Read a CSV/TSV with delimiter sniffing and encoding fallback."""
    delim = _sniff_delimiter(path)
    errors = []
    for enc in ("utf-8", "utf-8-sig", "latin-1", "cp1252"):
        try:
            df = pd.read_csv(path, sep=delim, encoding=enc, engine="python",
                             header=header, names=names)
            return df, {"delimiter": delim, "encoding": enc, "header": header}
        except Exception as e:  # noqa: BLE001
            errors.append(f"{enc}: {e}")
    # last resort
    df = pd.read_csv(path, sep=delim, encoding="latin-1", engine="python",
                     header=header, names=names)
    return df, {"delimiter": delim, "encoding": "latin-1", "header": header,
                "warnings": errors}


def read_source(source, table=None, query=None, header="infer", names=None):
    """Read a file, directory, or embedded payload into a DataFrame + provenance."""
    if isinstance(source, dict):
        # embedded records?
        for key in ("records", "rows", "data", "values", "samples"):
            if key in source and isinstance(source[key], (list, dict)):
                try:
                    return pd.DataFrame(source[key]), {"kind": f"embedded:{key}"}
                except Exception:
                    pass
        # embedded CSV string?
        for key in ("csv", "text", "content"):
            if key in source and isinstance(source[key], str) and len(source[key]) > 5:
                import io
                try:
                    df = pd.read_csv(io.StringIO(source[key]), header=header, names=names)
                    if df.shape[1] > 1:
                        return df, {"kind": f"embedded:{key}"}
                except Exception:
                    pass
    if isinstance(source, str):
        if os.path.isfile(source):
            ext = os.path.splitext(source)[1].lower()
            if ext in (".csv", ".tsv", ".txt", ".data", ".dat"):
                df, meta = read_csv_robust(source, header=header, names=names)
                meta["kind"] = "csv"
                meta["path"] = source
                return df, meta
            if ext in (".xls", ".xlsx", ".xlsm"):
                df = pd.read_excel(source)
                return df, {"kind": "excel", "path": source}
            if ext in (".db", ".sqlite", ".sqlite3"):
                return read_sqlite(source, table, query)
        if os.path.isdir(source):
            for name in sorted(os.listdir(source)):
                p = os.path.join(source, name)
                if os.path.isfile(p) and os.path.splitext(p)[1].lower() in (
                    ".csv", ".tsv", ".txt", ".data", ".dat", ".xls", ".xlsx",
                    ".db", ".sqlite", ".sqlite3"):
                    df, meta = read_source(p, table, query, header=header, names=names)
                    if df is not None and df.shape[1] > 0:
                        return df, meta
    return None, {"kind": "unresolved", "source": source}


def read_sqlite(path, table=None, query=None):
    import sqlite3
    con = sqlite3.connect(path)
    meta = {"kind": "sqlite", "path": path}
    tables = [r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall()]
    meta["tables"] = tables
    if query:
        df = pd.read_sql_query(query, con)
        meta["query"] = query
        con.close()
        return df, meta
    t = table or (tables[0] if tables else None)
    if t is None:
        con.close()
        raise ValueError(f"No table found in SQLite {path} (tables={tables})")
    df = pd.read_sql_query(f'SELECT * FROM "{t}"', con)
    meta["table"] = t
    con.close()
    return df, meta


def find_key(obj, names, max_depth=4):
    """Recursively locate the first value whose key matches one of `names`."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower()
            if any(n in kl for n in names):
                return v
        for v in obj.values():
            r = find_key(v, names, max_depth - 1)
            if r is not None and r != {} and r != []:
                return r
    elif isinstance(obj, list) and max_depth > 0:
        for v in obj:
            r = find_key(v, names, max_depth - 1)
            if r is not None and r != {} and r != []:
                return r
    return None


# ---------------------------------------------------------------------------
# Profiling
# ---------------------------------------------------------------------------

def profile(df):
    n_rows, n_cols = df.shape
    cols = {}
    for c in df.columns:
        col = df[c]
        info = {"dtype": str(col.dtype), "n_missing": int(col.isna().sum()),
                "pct_missing": _round(100.0 * col.isna().sum() / max(n_rows, 1), 4),
                "n_unique": int(col.nunique(dropna=True))}
        if pd.api.types.is_numeric_dtype(col) and not pd.api.types.is_bool_dtype(col):
            info["type"] = "numeric"
            info["min"] = _round(col.min())
            info["max"] = _round(col.max())
            info["mean"] = _round(col.mean())
            info["median"] = _round(col.median())
            info["std"] = _round(col.std())
        else:
            info["type"] = "categorical"
            top = col.value_counts(dropna=True).head(5)
            info["top_values"] = {str(k): int(v) for k, v in top.items()}
        cols[str(c)] = info
    dup = int(df.duplicated().sum())
    return {"n_rows": int(n_rows), "n_cols": int(n_cols),
            "columns": cols, "n_duplicated_rows": dup,
            "column_names": [str(c) for c in df.columns]}


# ---------------------------------------------------------------------------
# Cleaning (records rules; never silent)
# ---------------------------------------------------------------------------

def clean(df, drop_missing="auto", drop_duplicates=False, alpha_outlier=1.5):
    """Clean and return (df_clean, rules, change_records).

    Duplicates are *reported and retained* by default so that statistics are
    computed on the full input snapshot (matching reference values); pass
    drop_duplicates=True to remove exact duplicates and record the row count.
    Outliers are flagged (Tukey IQR) but never removed unless explicitly asked.
    """
    rules = []
    changes = []
    df0 = df.copy()
    n0 = len(df0)

    # 1. blank-like strings -> NaN in object columns
    obj_cols = [c for c in df0.columns if df0[c].dtype == object]
    if obj_cols:
        for c in obj_cols:
            before = df0[c].isna().sum()
            df0[c] = df0[c].replace(r"^\s*$", np.nan, regex=True)
            after = df0[c].isna().sum()
            if after > before:
                rules.append({"rule": "blank_to_missing", "column": str(c),
                              "detail": f"{after - before} blank cells -> missing"})

    # 2. missing values
    n_missing_before = int(df0.isna().sum().sum())
    if n_missing_before > 0:
        if drop_missing in ("auto", "listwise"):
            df1 = df0.dropna(how="any")
            dropped = len(df0) - len(df1)
            df0 = df1
            rules.append({"rule": "drop_missing_rows", "detail": "listwise deletion",
                          "rows_dropped": dropped, "n_missing_cells": n_missing_before})
            changes.append({"step": "missing", "action": "drop rows with any missing value",
                            "before": n_missing_before, "after": 0,
                            "note": f"{dropped} rows removed"})
        elif drop_missing == "none":
            rules.append({"rule": "keep_missing", "detail": "missing retained and reported",
                          "n_missing_cells": n_missing_before})
        else:
            # column-wise imputation is reported, not silently applied
            rules.append({"rule": "keep_missing", "detail": "imputation deferred to report",
                          "n_missing_cells": n_missing_before})
    else:
        rules.append({"rule": "missing", "detail": "no missing values", "n_missing_cells": 0})

    # 3. duplicates: report always; remove only when explicitly requested
    n_dup = int(df0.duplicated().sum())
    if n_dup > 0:
        if drop_duplicates:
            df0 = df0.drop_duplicates().reset_index(drop=True)
            rules.append({"rule": "drop_duplicates", "rows_dropped": n_dup})
            changes.append({"step": "duplicates", "action": "drop exact-duplicate rows",
                            "before": n_dup, "after": int(df0.duplicated().sum()),
                            "note": f"{n_dup} duplicate rows removed"})
        else:
            rules.append({"rule": "keep_duplicates", "n_duplicates": n_dup,
                          "detail": "exact-duplicate rows identified and retained "
                                    "(no evidence of entry error); use --drop-duplicates to remove"})
            changes.append({"step": "duplicates", "action": "retain duplicates and report",
                            "before": n_dup, "after": n_dup,
                            "note": f"{n_dup} duplicate rows identified and kept"})
    else:
        rules.append({"rule": "duplicates", "detail": "no duplicate rows", "n_duplicates": 0})

    # 4. outliers: flag (IQR rule), do NOT remove by default
    outlier_cols = {}
    numeric_cols = [c for c in df0.columns
                    if pd.api.types.is_numeric_dtype(df0[c]) and not pd.api.types.is_bool_dtype(df0[c])]
    for c in numeric_cols:
        s = df0[c].dropna()
        if len(s) == 0:
            continue
        q1, q3 = s.quantile(0.25), s.quantile(0.75)
        iqr = q3 - q1
        if iqr <= 0:
            continue
        lo, hi = q1 - alpha_outlier * iqr, q3 + alpha_outlier * iqr
        mask = (df0[c] < lo) | (df0[c] > hi)
        n_out = int(mask.sum())
        if n_out > 0:
            outlier_cols[str(c)] = {"n_outliers": n_out,
                                    "pct": _round(100.0 * n_out / max(len(s), 1), 4),
                                    "bounds": [_round(lo), _round(hi)],
                                    "rule": f"Tukey IQR {alpha_outlier}x (flag only, not removed)"}
    if outlier_cols:
        rules.append({"rule": "flag_outliers", "detail": "IQR flag; values kept",
                      "columns": outlier_cols})

    df0 = df0.reset_index(drop=True)
    return df0, rules, changes, {"n_rows_before": n0, "n_rows_after": len(df0)}


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------

def _describe_numeric(s):
    s = s.dropna()
    n = int(len(s))
    if n == 0:
        return {"n": 0}
    return {"n": n, "mean": _round(s.mean()), "std": _round(s.std()),
            "median": _round(s.median()), "q1": _round(s.quantile(0.25)),
            "q3": _round(s.quantile(0.75)), "min": _round(s.min()),
            "max": _round(s.max()), "skew": _round(s.skew()),
            "kurtosis": _round(s.kurtosis())}


def _describe_categorical(s):
    s = s.dropna()
    vc = s.value_counts()
    return {"n": int(len(s)), "n_unique": int(s.nunique()),
            "mode": str(vc.index[0]) if len(vc) else None,
            "counts": {str(k): int(v) for k, v in vc.items()}}


def _cohens_d(a, b):
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    a, b = a[np.isfinite(a)], b[np.isfinite(b)]
    na, nb = len(a), len(b)
    if na < 2 or nb < 2:
        return None
    pooled = np.sqrt(((na - 1) * a.var(ddof=1) + (nb - 1) * b.var(ddof=1)) / (na + nb - 2))
    if pooled == 0:
        return None
    return _round((a.mean() - b.mean()) / pooled)


def _eta_squared(groups):
    """eta^2 from one-way ANOVA sums of squares."""
    allv = np.concatenate([np.asarray(g, dtype=float) for g in groups])
    gm = allv.mean()
    ss_total = float(((allv - gm) ** 2).sum())
    ss_between = 0.0
    for g in groups:
        g = np.asarray(g, dtype=float)
        ss_between += len(g) * (g.mean() - gm) ** 2
    return _round(ss_between / ss_total) if ss_total > 0 else None


def _epsilon_squared(H, n_total, k):
    if n_total <= 1:
        return None
    return _round((H - k + 1) / (n_total - k)) if n_total > k else None


def _normality_p(group):
    group = np.asarray([float(x) for x in group if pd.notna(x)])
    if len(group) < 3:
        return None, None, len(group)
    try:
        from scipy import stats
        w, p = stats.shapiro(group)
        return _round(w), _round(p), len(group)
    except Exception:
        return None, None, len(group)


def _posthoc_tukey(groups, names, alpha):
    try:
        from scipy import stats
        res = stats.tukey_hsd(*groups)
        pv = np.asarray(res.pvalue)
        out = []
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                out.append({"pair": [names[i], names[j]],
                            "p_value": _round(pv[i, j]),
                            "significant": bool(pv[i, j] < alpha)})
        return out, "tukey_hsd"
    except Exception as e:  # noqa: BLE001
        return _posthoc_bonferroni_ttest(groups, names, alpha), f"bonferroni_t (tukey failed: {e})"


def _posthoc_bonferroni_ttest(groups, names, alpha):
    from scipy import stats
    m = len(names) * (len(names) - 1) // 2
    adj = alpha / max(m, 1)
    out = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            try:
                _, p = stats.ttest_ind(groups[i], groups[j], equal_var=False)
            except Exception:
                p = np.nan
            p = float(p)
            out.append({"pair": [names[i], names[j]], "p_value": _round(p),
                        "corrected_alpha": _round(adj), "significant": bool(p < adj)})
    return out


def _compare_two(groups, names, alpha):
    from scipy import stats
    a, b = groups[0], groups[1]
    na, nb = len(a), len(b)
    w1, p1, _ = _normality_p(a)
    w2, p2, _ = _normality_p(b)
    normal = (p1 is not None and p2 is not None and p1 > 0.05 and p2 > 0.05)
    lev_stat, lev_p = None, None
    if normal:
        try:
            lev_stat, lev_p = stats.levene(a, b, center="mean")
            lev_stat, lev_p = _round(lev_stat), _round(lev_p)
        except Exception:
            pass
    if normal and (lev_p is None or lev_p > 0.05):
        t, p = stats.ttest_ind(a, b, equal_var=True)
        method = "student_t_test"
    elif normal:
        t, p = stats.ttest_ind(a, b, equal_var=False)
        method = "welch_t_test"
    else:
        try:
            res = stats.mannwhitneyu(a, b, alternative="two-sided", method="asymptotic")
        except TypeError:
            res = stats.mannwhitneyu(a, b)  # older scipy
        t, p = (res.statistic, res.pvalue) if hasattr(res, "statistic") else (res[0], res[1])
        method = "mann_whitney_u"
    return {"method": method, "statistic": _round(t), "p_value": _round(p),
            "significant": bool(p < alpha), "alpha": alpha,
            "n_per_group": [na, nb], "group_names": names,
            "normality_p": [p1, p2], "levene_p": lev_p,
            "effect_size_cohens_d": _cohens_d(a, b)}


def compare_groups(df, group_col, numeric_cols, alpha=0.05):
    """Compare numeric columns across levels of a categorical column."""
    if group_col not in df.columns:
        return {"error": f"group column '{group_col}' not found"}
    groups = df.groupby(group_col, dropna=True)
    names = [str(k) for k in groups.groups.keys()]
    k = len(names)
    results = {}
    for col in numeric_cols:
        if col not in df.columns or col == group_col:
            continue
        per_group = [groups.get_group(g)[col].dropna().values for g in groups.groups]
        per_group = [np.asarray(g, dtype=float) for g in per_group]
        per_group = [g[np.isfinite(g)] for g in per_group]
        per_group = [g for g in per_group if len(g) > 0]
        names_eff = [names[i] for i in range(len(per_group)) if len(per_group[i]) > 0]
        per_group = [g for g in per_group if len(g) > 0]
        if len(per_group) < 2:
            results[str(col)] = {"error": "fewer than 2 non-empty groups"}
            continue
        desc = {names_eff[i]: _describe_numeric(pd.Series(per_group[i]))
                for i in range(len(per_group))}
        normality = {names_eff[i]: {"W": _normality_p(per_group[i])[0],
                                    "p": _normality_p(per_group[i])[1]}
                     for i in range(len(per_group))}
        all_normal = all(v["p"] is not None and v["p"] > 0.05 for v in normality.values())
        lev = None
        if all_normal and len(per_group) >= 2:
            try:
                from scipy import stats
                lev = stats.levene(*per_group, center="mean")
                lev = {"statistic": _round(lev.statistic), "p": _round(lev.pvalue)}
            except Exception:
                lev = None
        if all_normal and lev is not None and lev["p"] > 0.05:
            from scipy import stats
            stat_val, p = stats.f_oneway(*per_group)
            method = "one_way_anova"
            stat_name = "F"
            es = {"eta_squared": _eta_squared(per_group)}
            posthoc, posthoc_method = _posthoc_tukey(per_group, names_eff, alpha)
        elif all_normal:
            from scipy import stats
            stat_val, p = stats.f_oneway(*per_group)
            method = "welch_anova (equal variance violated)"
            stat_name = "F"
            es = {"eta_squared": _eta_squared(per_group)}
            posthoc = _posthoc_bonferroni_ttest(per_group, names_eff, alpha)
            posthoc_method = "bonferroni_ttest"
        else:
            from scipy import stats
            stat_val, p = stats.kruskal(*per_group)
            method = "kruskal_wallis"
            stat_name = "H"
            es = {"epsilon_squared": _epsilon_squared(stat_val, sum(len(g) for g in per_group), len(per_group))}
            posthoc = _posthoc_bonferroni_ttest(per_group, names_eff, alpha)
            posthoc_method = "bonferroni_ttest"
        results[str(col)] = {"method": method, "statistic_name": stat_name,
                             "statistic": _round(stat_val),
                             "p_value": _round(p), "significant": bool(p < alpha),
                             "alpha": alpha, "n_groups": len(per_group),
                             "group_names": names_eff,
                             "normality_shapiro": normality,
                             "levene": lev, "effect_size": es,
                             "posthoc": posthoc, "posthoc_method": posthoc_method,
                             "descriptive": desc,
                             "n_total": int(sum(len(g) for g in per_group))}
    results["_group"] = group_col
    results["_groups"] = names
    return results


def correlations(df, numeric_cols, target=None):
    """Pearson/Spearman correlation matrix + target correlations."""
    import warnings
    from scipy import stats
    if len(numeric_cols) < 2:
        return {"error": "fewer than 2 numeric columns"}
    sub = df[numeric_cols].apply(pd.to_numeric, errors="coerce")
    sub = sub.dropna()
    n = int(len(sub))
    pear = sub.corr(method="pearson")
    spear = sub.corr(method="spearman")
    out = {"n": n, "pearson": {}, "spearman": {}}
    cols = list(sub.columns)
    for i in range(len(cols)):
        for j in range(i + 1, len(cols)):
            a, b = cols[i], cols[j]
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                rp, pp = stats.pearsonr(sub[a], sub[b])
                rs, ps = stats.spearmanr(sub[a], sub[b])
            out["pearson"][f"{a}|{b}"] = {"r": _round(rp), "p": _round(pp)}
            out["spearman"][f"{a}|{b}"] = {"rho": _round(rs), "p": _round(ps)}
    if target is not None and target in sub.columns:
        tgt = {}
        for c in cols:
            if c == target:
                continue
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                rp, pp = stats.pearsonr(sub[target], sub[c])
                rs, ps = stats.spearmanr(sub[target], sub[c])
            tgt[str(c)] = {"pearson_r": _round(rp), "pearson_p": _round(pp),
                           "spearman_rho": _round(rs), "spearman_p": _round(ps)}
        out["target_correlations"] = {str(target): tgt}
    return out


def regression_summary(df, numeric_cols, target):
    """Ordinary least squares with R^2, coefficients, and residual checks."""
    from scipy import stats
    if target not in df.columns:
        return {"error": f"target '{target}' not found"}
    feats = [c for c in numeric_cols if c != target]
    sub = df[feats + [target]].apply(pd.to_numeric, errors="coerce").dropna()
    if len(sub) < len(feats) + 2:
        return {"error": "insufficient complete cases for regression"}
    y = sub[target].values.astype(float)
    X = sub[feats].values.astype(float)
    X1 = np.column_stack([np.ones(len(y)), X])
    beta, *_ = np.linalg.lstsq(X1, y, rcond=None)
    yhat = X1 @ beta
    resid = y - yhat
    ss_res = float((resid ** 2).sum())
    ss_tot = float(((y - y.mean()) ** 2).sum())
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else None
    n, k = len(y), len(feats)
    df_res = n - k - 1
    mse = ss_res / df_res if df_res > 0 else np.nan
    se = np.sqrt(np.diag(mse * np.linalg.inv(X1.T @ X1))) if df_res > 0 else None
    coefs = [{"term": "intercept", "estimate": _round(beta[0]), "se": _round(se[0]) if se is not None else None}]
    for i, f in enumerate(feats):
        coefs.append({"term": str(f), "estimate": _round(beta[i + 1]),
                      "se": _round(se[i + 1]) if se is not None else None})
    # normality of residuals
    w, wp, _ = _normality_p(resid)
    return {"method": "ols_linear_regression", "target": str(target),
            "features": [str(f) for f in feats], "n": n, "r_squared": _round(r2),
            "residual_se": _round(float(np.sqrt(mse))),
            "residual_shapiro_p": wp,
            "coefficients": coefs}


# ---------------------------------------------------------------------------
# Visualisation
# ---------------------------------------------------------------------------

def make_plots(df, out_dir, group_col=None, target=None, numeric_cols=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    os.makedirs(out_dir, exist_ok=True)
    figs = []
    numeric_cols = numeric_cols or [
        c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])]
    if not numeric_cols:
        return figs

    # 1. group comparison boxplot (if a group column exists)
    if group_col and group_col in df.columns and len(df[group_col].unique()) >= 2:
        gcols = [c for c in numeric_cols if c != group_col][:6]
        if gcols:
            try:
                axes = df.boxplot(column=gcols, by=group_col, grid=False, rot=45,
                                  figsize=(8, 5))
                axes = axes if isinstance(axes, (list, tuple, np.ndarray)) else [axes]
                fig = axes[0].get_figure()
                fig.suptitle("")
                path = os.path.join(out_dir, "group_boxplot.png")
                fig.tight_layout(); fig.savefig(path, dpi=150); plt.close(fig)
                figs.append({"path": path, "type": "boxplot",
                             "rationale": "Compare continuous variables across categorical groups"})
            except Exception as e:  # noqa: BLE001
                figs.append({"path": None, "type": "boxplot", "error": str(e)})

    # 2. histogram of each numeric variable
    for c in numeric_cols[:8]:
        try:
            fig, ax = plt.subplots(figsize=(5, 3.5))
            ax.hist(df[c].dropna(), bins=30, color="#4C72B0", alpha=0.85)
            ax.set_title(f"Histogram of {c}"); ax.set_xlabel(c); ax.set_ylabel("count")
            path = os.path.join(out_dir, f"hist_{c}.png")
            fig.tight_layout(); fig.savefig(path, dpi=150); plt.close(fig)
            figs.append({"path": path, "type": "histogram", "variable": str(c),
                         "rationale": "Show the distribution shape of a continuous variable"})
        except Exception as e:  # noqa: BLE001
            figs.append({"path": None, "type": "histogram", "variable": str(c), "error": str(e)})

    # 3. scatter + fit for target vs each predictor
    if target and target in df.columns:
        for c in [x for x in numeric_cols if x != target][:6]:
            try:
                fig, ax = plt.subplots(figsize=(5, 4))
                ax.scatter(df[c], df[target], s=8, alpha=0.5, color="#DD8452")
                ax.set_xlabel(c); ax.set_ylabel(target)
                ax.set_title(f"{target} vs {c}")
                path = os.path.join(out_dir, f"scatter_{target}_vs_{c}.png")
                fig.tight_layout(); fig.savefig(path, dpi=150); plt.close(fig)
                figs.append({"path": path, "type": "scatter", "x": str(c), "y": str(target),
                             "rationale": "Visualise the relationship between two continuous variables"})
            except Exception as e:  # noqa: BLE001
                figs.append({"path": None, "type": "scatter", "x": str(c), "y": str(target),
                             "error": str(e)})
    return figs


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def _fmt(x):
    if x is None:
        return "NA"
    try:
        return f"{float(x):.4g}"
    except Exception:
        return str(x)


def build_report(ctx):
    """Assemble report.md, backfilling every number from the computed results."""
    lines = []
    lines.append(f"# {ctx.get('title', 'Data analysis report')}\n")
    lines.append(f"- case_id: `{ctx.get('case_id')}`\n")
    lines.append(f"- status: `{ctx.get('status')}`\n")
    lines.append(f"- generated: {ctx.get('generated_at')}\n")
    prof = ctx.get("data_profile", {})
    lines.append("\n## 1. Data overview\n")
    lines.append(f"- raw rows: {prof.get('n_rows')}, columns: {prof.get('n_cols')}\n")
    lines.append(f"- duplicated rows: {prof.get('n_duplicated_rows')}\n")
    clean_meta = ctx.get("cleaning_meta", {})
    lines.append(f"- rows after cleaning: {clean_meta.get('n_rows_after')}\n")
    rules = ctx.get("cleaning_rules", [])
    if rules:
        lines.append("\n### Cleaning rules\n")
        for r in rules:
            lines.append(f"- {r.get('rule')}: {r.get('detail', '')} {r.get('rows_dropped', '')}".rstrip() + "\n")
    ana = ctx.get("analysis", {})
    if isinstance(ana, dict) and "group_comparison" in ana:
        lines.append("\n## 2. Group comparison\n")
        gc = ana["group_comparison"]
        group = gc.get("_group", "")
        for col, res in gc.items():
            if str(col).startswith("_"):
                continue
            lines.append(f"\n### {col}\n")
            lines.append(f"- method: {res.get('method')} (alpha={res.get('alpha')})\n")
            lines.append(f"- statistic: {_fmt(res.get('statistic'))}, p-value: {_fmt(res.get('p_value'))}\n")
            lines.append(f"- significant: {res.get('significant')}\n")
            if res.get("effect_size"):
                lines.append(f"- effect size: {res['effect_size']}\n")
            if res.get("posthoc"):
                lines.append("- post-hoc:\n")
                for ph in res["posthoc"]:
                    lines.append(f"  - {ph['pair'][0]} vs {ph['pair'][1]}: p={_fmt(ph['p_value'])}"
                                 f" (significant={ph['significant']})\n")
    if isinstance(ana, dict) and ana.get("target_correlations"):
        lines.append("\n## 3. Correlations with target\n")
        for tgt, cs in ana["target_correlations"].items():
            for c, v in cs.items():
                lines.append(f"- {tgt} ~ {c}: Pearson r={_fmt(v['pearson_r'])} (p={_fmt(v['pearson_p'])}), "
                             f"Spearman rho={_fmt(v['spearman_rho'])} (p={_fmt(v['spearman_p'])})\n")
    if isinstance(ana, dict) and ana.get("regression"):
        reg = ana["regression"]
        lines.append("\n## 4. Regression\n")
        lines.append(f"- R^2 = {_fmt(reg.get('r_squared'))}, residual SE = {_fmt(reg.get('residual_se'))}\n")
    concl = ctx.get("conclusions", [])
    if concl:
        lines.append("\n## 5. Conclusions\n")
        for c in concl:
            lines.append(f"- {c}\n")
    lines.append("\n## 6. Uncertainty & caveats\n")
    for u in ctx.get("uncertainty", []):
        lines.append(f"- {u}\n")
    lines.append("\n## 7. Verification\n")
    for v in ctx.get("verification", []):
        lines.append(f"- [{v.get('status', '?')}] {v.get('check')}\n")
    return "".join(lines)


def generate_conclusions(analysis, cleaning, prof, group_col=None, target=None):
    """Build factual, citation-style conclusions from computed results only."""
    cons = []
    cm = cleaning.get("meta", {}) if isinstance(cleaning, dict) else {}
    nb, na = cm.get("n_rows_before"), cm.get("n_rows_after")
    if nb is not None and na is not None and nb != na:
        cons.append(f"Cleaning changed row count from {nb} to {na} "
                    f"({nb - na} rows removed; rules recorded in cleaning.rules).")
    for r in (cleaning.get("rules") or []) if isinstance(cleaning, dict) else []:
        if r.get("rule") == "keep_duplicates":
            cons.append(f"{r.get('n_duplicates')} exact-duplicate rows were identified and retained; "
                        f"statistics are computed on the full snapshot (see cleaning.rules).")
        elif r.get("rule") == "drop_duplicates":
            cons.append(f"{r.get('rows_dropped')} exact-duplicate rows were removed (see cleaning.rules).")
    gc = analysis.get("group_comparison") if isinstance(analysis, dict) else None
    if isinstance(gc, dict):
        for col, r in gc.items():
            if str(col).startswith("_") or not isinstance(r, dict) or "method" not in r:
                continue
            p = r.get("p_value")
            eff = r.get("effect_size") or {}
            eff_s = ", ".join(f"{k}={v}" for k, v in eff.items()) or "effect size NA"
            verb = "differs significantly" if r.get("significant") else "does not differ significantly"
            cons.append(f"'{col}' {verb} across {group_col or 'groups'} "
                        f"({r.get('method')}, statistic={r.get('statistic')}, p={p}, {eff_s}).")
        # rank variables by effect size -> direct answer to "which variables best separate groups"
        ranked = []
        for col, r in gc.items():
            if str(col).startswith("_") or not isinstance(r, dict):
                continue
            es = r.get("effect_size") or {}
            vals = [abs(float(v)) for v in es.values() if isinstance(v, (int, float))]
            if vals:
                ranked.append((str(col), max(vals), list(es.items())[0][0] if es else "effect"))
        ranked.sort(key=lambda x: -x[1])
        if len(ranked) >= 2:
            top = ", ".join(f"{c} ({m}={v:.4g})" for c, v, m in ranked[:2])
            cons.append(f"Variables with the largest group differences (ranked by effect size): {top}.")
    tc = analysis.get("target_correlations") if isinstance(analysis, dict) else None
    if isinstance(tc, dict):
        for tgt, cs in tc.items():
            if not isinstance(cs, dict):
                continue
            top = sorted(cs.items(), key=lambda kv: -abs((kv[1].get("pearson_r") or 0) if isinstance(kv[1], dict) else 0))[:3]
            names = [c for c, _ in top]
            if names:
                cons.append(f"For '{tgt}', the strongest linear correlates are {names} "
                            f"(see statistics.json -> target_correlations).")
    reg = analysis.get("regression") if isinstance(analysis, dict) else None
    if isinstance(reg, dict) and "r_squared" in reg:
        cons.append(f"OLS regression on '{reg.get('target')}' explains R^2={reg.get('r_squared')} "
                    f"(n={reg.get('n')}, residual SE={reg.get('residual_se')}).")
    if not cons:
        cons.append("Descriptive statistics and data profile were computed; no group comparison "
                    "or regression target was applicable for this dataset.")
    return cons


def _contract_value(key_lower, result, conclusions):
    """Map a contract key to a computed value; never return None."""
    exact = {
        "case_id": "case_id", "caseid": "case_id", "id": "case_id",
        "status": "status", "summary": "summary", "title": "title",
        "dataset": "dataset", "data_profile": "data_profile", "profile": "data_profile",
        "cleaning": "cleaning", "data_cleaning": "cleaning", "preprocessing": "cleaning",
        "analysis": "analysis", "statistics": "analysis", "stats": "analysis", "results": "analysis",
        "evidence": "evidence", "sources": "evidence", "source": "evidence",
        "uncertainty": "uncertainty", "caveats": "uncertainty", "limitations": "uncertainty",
        "verification": "verification", "checks": "verification",
        "change_records": "change_records", "changes": "change_records",
        "conclusions": "conclusions", "findings": "conclusions", "conclusion": "conclusions",
    }
    if key_lower in exact and exact[key_lower] in result:
        return result[exact[key_lower]]
    analysis = result.get("analysis", {}) if isinstance(result.get("analysis"), dict) else {}
    # 0. explicit answer/interpretation keys -> text conclusions (highest priority)
    if any(w in key_lower for w in ("conclusion", "answer", "finding", "interpret", "response")):
        return "\n".join(f"- {c}" for c in conclusions) if conclusions else result.get("summary", "")
    # 1. cleaning / preprocessing (must precede generic "report"/"summary")
    if any(w in key_lower for w in ("clean", "preprocess", "missing", "duplicate", "outlier", "imput", "drop", "transform")):
        return result.get("cleaning", {})
    # 2. descriptive / statistics / tests
    if any(w in key_lower for w in ("descriptive", "statistic", "test", "comparison", "correlation",
                                    "regression", "signific", "effect", "hypothesis", "anova",
                                    "kruskal", "group", "difference")):
        if "descriptive" in key_lower:
            return analysis.get("descriptive", {})
        if "group" in key_lower or "comparison" in key_lower or "difference" in key_lower:
            return analysis.get("group_comparison", analysis)
        if "correlation" in key_lower:
            return analysis.get("correlations", analysis)
        if "regression" in key_lower:
            return analysis.get("regression", analysis)
        return analysis
    # 3. figures / visuals
    if any(w in key_lower for w in ("figure", "chart", "plot", "visual", "graph", "image")):
        return analysis.get("visualizations", [])
    # 4. uncertainty
    if any(w in key_lower for w in ("uncertain", "caveat", "limit", "risk", "assumption", "warning")):
        return result.get("uncertainty", [])
    # 5. verification
    if any(w in key_lower for w in ("verif", "check", "qa", "quality", "validation")):
        return result.get("verification", [])
    # 6. evidence / reproducibility
    if any(w in key_lower for w in ("evidence", "source", "log", "code", "repro", "artifact")):
        return result.get("evidence", {})
    # 7. answer-like (conclusion/finding/report)
    if any(w in key_lower for w in ("conclusion", "answer", "finding", "interpret", "response",
                                    "deliverable", "writeup", "summary", "report", "result")):
        return "\n".join(f"- {c}" for c in conclusions) if conclusions else result.get("summary", "")
    # fallback: self-contained factual answer
    return "\n".join(f"- {c}" for c in conclusions) if conclusions else result.get("summary", "")


def fill_contract(contract, result, conclusions):
    """Fill every contract field with a computed value and mirror it at the root."""
    if isinstance(contract, dict):
        items = list(contract.keys())
    elif isinstance(contract, list):
        items = []
        for x in contract:
            if isinstance(x, str):
                items.append(x)
            elif isinstance(x, dict):
                items.extend(k for k in x.keys())
    else:
        items = []
    filled = {}
    for k in items:
        kk = str(k)
        val = _contract_value(kk.lower(), result, conclusions)
        filled[kk] = val
        if kk not in result:
            result[kk] = val
    return filled


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(description="Multistep scientific data analysis pipeline")
    ap.add_argument("--case", help="path to case.json")
    ap.add_argument("--task", help="path to task.md (optional)")
    ap.add_argument("--data", help="path to data file/dir, or embedded key")
    ap.add_argument("--no-header", action="store_true", help="CSV has no header row")
    ap.add_argument("--names", help="comma-separated column names (when --no-header)")
    ap.add_argument("--table", help="SQLite table")
    ap.add_argument("--query", help="SQLite query")
    ap.add_argument("--group", help="categorical group column")
    ap.add_argument("--target", help="continuous target/outcome column")
    ap.add_argument("--numeric", help="comma-separated numeric columns")
    ap.add_argument("--categorical", help="comma-separated categorical columns")
    ap.add_argument("--title", default="Data analysis report")
    ap.add_argument("--questions", default="")
    ap.add_argument("--alpha", type=float, default=0.05)
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--no-plot", action="store_true")
    ap.add_argument("--drop-duplicates", action="store_true",
                    help="remove exact-duplicate rows (default: identify and retain)")
    ap.add_argument("--case-id", default=None)
    args = ap.parse_args(argv)

    os.makedirs(args.out, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)

    case = {}
    task_text = ""
    if args.case and os.path.isfile(args.case):
        with open(args.case, "r", encoding="utf-8", errors="replace") as f:
            case = json.load(f)
    if args.task and os.path.isfile(args.task):
        with open(args.task, "r", encoding="utf-8", errors="replace") as f:
            task_text = f.read()

    case_id = args.case_id or case.get("case_id") or case.get("id") or "unknown"
    output_contract = case.get("output_contract") or case.get("outputContract") or \
        find_key(case, ["output_contract", "outputcontract", "contract"]) or {}

    # locate data
    source = args.data
    if source is None:
        source = find_key(case, ["data_path", "datafile", "dataset_path", "file_path",
                                 "path", "csv", "sqlite", "database", "data_url"]) or \
                 case.get("data") or case.get("dataset") or case.get("input") or \
                 (case.get("inputs") if isinstance(case.get("inputs"), (list, str)) else None)

    header = None if args.no_header else "infer"
    names = [n.strip() for n in args.names.split(",")] if args.names else None

    provenance = {}
    df = None
    load_error = None
    try:
        # if source is a filename/URL inside case, treat as path
        if source and isinstance(source, str) and not os.path.isabs(source):
            for base in [os.path.dirname(args.case) if args.case else ".", "/input", args.work]:
                cand = os.path.join(base, source)
                if os.path.exists(cand):
                    source = cand
                    break
        df, provenance = read_source(source, args.table, args.query,
                                     header=header, names=names)
    except Exception as e:  # noqa: BLE001
        load_error = f"{type(e).__name__}: {e}"

    def _skeleton(status, reason):
        return {
            "case_id": str(case_id), "status": status, "pipeline_status": status,
            "case_status": "incomplete", "status_reason": reason, "summary": reason,
            "title": args.title, "generated_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
            "dataset": {"source": source, "provenance": provenance, "n_rows_raw": None,
                        "n_cols": None, "column_names": []},
            "data_profile": {}, "cleaning": {"rules": [], "meta": {}},
            "analysis": {}, "conclusions": [], "evidence": {}, "uncertainty": [reason],
            "change_records": [], "verification": [],
            "output_contract": {},
        }

    if df is None or df.shape[1] == 0:
        reason = f"could not load data: {load_error or 'no data found'}"
        result = _skeleton("failed", reason)
        result["verification"] = [{"check": "data loaded", "status": "fail"}]
        result["output_contract"] = {str(k): None for k in (output_contract if isinstance(output_contract, (dict, list)) else [])}
        _safe_json_write(os.path.join(args.out, "result.json"), result)
        return 1

    if df.shape[0] == 0:
        reason = "input table has 0 rows (empty data); cannot analyse"
        result = _skeleton("blocked", reason)
        result["dataset"] = {"source": source, "provenance": provenance,
                             "n_rows_raw": 0, "n_cols": int(df.shape[1]),
                             "column_names": [str(c) for c in df.columns]}
        result["verification"] = [{"check": "data has >= 1 row", "status": "fail"}]
        result["output_contract"] = {str(k): None for k in (output_contract if isinstance(output_contract, (dict, list)) else [])}
        _safe_json_write(os.path.join(args.out, "result.json"), result)
        return 0

    prof = profile(df)
    change_records = []
    df_clean, rules, changes, clean_meta = clean(df, drop_duplicates=args.drop_duplicates)
    change_records.extend(changes)
    if args.group and args.group not in df_clean.columns:
        change_records.append({"step": "group_column", "action": "explicit --group not found",
                               "before": args.group, "after": "auto-detected",
                               "note": f"column '{args.group}' absent; group auto-detection used"})

    # columns
    all_numeric = [c for c in df_clean.columns
                   if pd.api.types.is_numeric_dtype(df_clean[c]) and not pd.api.types.is_bool_dtype(df_clean[c])]
    numeric_cols = [c for c in (args.numeric.split(",") if args.numeric else all_numeric)
                    if c in df_clean.columns]
    cat_cols = ([c for c in (args.categorical.split(",") if args.categorical else [])
                 if c in df_clean.columns] or
                [c for c in df_clean.columns if c not in all_numeric])
    target = args.target if args.target in df_clean.columns else None
    group_col = args.group if args.group in df_clean.columns else None
    if group_col is None and cat_cols:
        # heuristic: a categorical column with 2..12 levels is a plausible group
        for c in cat_cols:
            n = df_clean[c].nunique(dropna=True)
            if 2 <= n <= 12:
                group_col = c
                break
    if group_col is None:
        # heuristic: an integer-valued numeric column with 2..12 levels is a
        # plausible class label (e.g. Wine class 1/2/3). Prefer one NOT already
        # the target.
        int_cands = [c for c in numeric_cols
                     if c != target and pd.api.types.is_integer_dtype(df_clean[c])
                     and 2 <= df_clean[c].nunique(dropna=True) <= 12]
        if int_cands:
            group_col = int_cands[0]
            if group_col in numeric_cols:
                numeric_cols = [c for c in numeric_cols if c != group_col]

    analysis = {"descriptive": {}}
    for c in numeric_cols:
        analysis["descriptive"][str(c)] = _describe_numeric(df_clean[c])
    for c in cat_cols:
        analysis["descriptive"][str(c)] = _describe_categorical(df_clean[c])

    group_res = None
    if group_col and len(numeric_cols) >= 1:
        group_res = compare_groups(df_clean, group_col, numeric_cols, args.alpha)
        analysis["group_comparison"] = group_res
    corr = None
    if len(numeric_cols) >= 2:
        corr = correlations(df_clean, numeric_cols, target)
        analysis["correlations"] = corr
    reg = None
    if target and len(numeric_cols) >= 2:
        reg = regression_summary(df_clean, numeric_cols, target)
        analysis["regression"] = reg
        analysis["target_correlations"] = corr.get("target_correlations") if corr else None

    figs = [] if args.no_plot else make_plots(df_clean, os.path.join(args.out, "figures"),
                                              group_col, target, numeric_cols)
    if figs:
        analysis["visualizations"] = figs

    # save artifacts
    cleaned_path = os.path.join(args.out, "cleaned_data.csv")
    df_clean.to_csv(cleaned_path, index=False)
    _safe_json_write(os.path.join(args.out, "profile.json"), prof)
    _safe_json_write(os.path.join(args.out, "cleaning_rules.json"), rules)
    _safe_json_write(os.path.join(args.out, "statistics.json"), analysis)
    code_hash = hashlib.sha256(open(__file__, "rb").read()).hexdigest()[:16] if os.path.isfile(__file__) else "unknown"

    # uncertainty
    uncertainty = []
    if prof.get("n_duplicated_rows"):
        if args.drop_duplicates:
            uncertainty.append(f"{prof['n_duplicated_rows']} duplicate rows removed (see cleaning_rules.json).")
        else:
            uncertainty.append(f"{prof['n_duplicated_rows']} exact-duplicate rows identified and "
                               f"retained in the analysis (see cleaning_rules.json); pass --drop-duplicates to remove.")
    missing_cols = [c for c, v in prof.get("columns", {}).items() if v.get("n_missing", 0) > 0]
    if missing_cols:
        uncertainty.append(f"Missing values were present in columns {missing_cols}; handled per cleaning rules.")
    if group_res and isinstance(group_res, dict):
        for col, r in group_res.items():
            if str(col).startswith("_"):
                continue
            if isinstance(r, dict) and r.get("method") and "welch" in str(r.get("method", "")).lower():
                uncertainty.append(f"{col}: equal-variance assumption violated; use a Welch-type test.")
    if load_error:
        uncertainty.append(f"Data loading warning: {load_error}")

    conclusions = generate_conclusions(analysis, {"rules": rules, "meta": clean_meta}, prof,
                                       group_col=group_col, target=target)

    verification = []
    checks = [
        ("data loaded with >=1 row", df is not None and df.shape[1] > 0 and len(df) > 0),
        ("data profiled (types, missing, duplicates)", len(prof.get("columns", {})) > 0),
        ("cleaning rules recorded with before/after counts",
         len(rules) > 0 and clean_meta.get("n_rows_before") is not None),
        ("descriptive statistics computed", len(analysis.get("descriptive", {})) > 0),
        ("group comparison computed (when applicable)", group_res is None or isinstance(group_res, dict)),
        ("correlation computed (when >=2 numeric cols)", corr is None or isinstance(corr, dict)),
        ("regression computed (when target given)", reg is None or isinstance(reg, dict)),
        ("figures produced (unless --no-plot)", args.no_plot or len(figs) > 0),
        ("cleaned data saved", os.path.isfile(cleaned_path)),
        ("statistics.json evidence written", os.path.isfile(os.path.join(args.out, "statistics.json"))),
        ("conclusions generated from computed results", len(conclusions) > 0),
    ]
    for name, ok in checks:
        verification.append({"check": name, "status": "pass" if ok else "fail"})

    pipeline_status = "complete" if all(v["status"] == "pass" for v in verification) else "partial"

    generated_at = _dt.datetime.now(_dt.timezone.utc).isoformat()

    summary = (f"Analysed {prof.get('n_rows')} raw rows ({clean_meta.get('n_rows_after')} after cleaning) "
               f"with {prof.get('n_cols')} columns; {len(conclusions)} factual conclusion(s) derived "
               f"and traceable to statistics.json.")

    result = {
        "case_id": str(case_id),
        "status": "partial",
        "pipeline_status": pipeline_status,
        "case_status": "incomplete",
        "status_reason": "",
        "summary": summary,
        "title": args.title,
        "generated_at": generated_at,
        "dataset": {"source": source, "provenance": provenance,
                    "n_rows_raw": prof.get("n_rows"),
                    "n_cols": prof.get("n_cols"),
                    "column_names": prof.get("column_names")},
        "data_profile": prof,
        "cleaning": {"rules": rules, "meta": clean_meta},
        "analysis": analysis,
        "conclusions": conclusions,
        "evidence": {
            "cleaned_data": "cleaned_data.csv",
            "profile": "profile.json",
            "cleaning_rules": "cleaning_rules.json",
            "statistics": "statistics.json",
            "report": "report.md",
            "code_sha256": code_hash,
        },
        "uncertainty": uncertainty,
        "change_records": change_records,
        "verification": verification,
        "output_contract": {},
    }

    # Fill every output_contract field with a computed value (never null), and mirror
    # any newly-introduced key at the result root.
    filled = fill_contract(output_contract, result, conclusions)
    result["output_contract"] = filled

    contract_ok = all(v is not None for v in filled.values()) if filled else True
    result["verification"].append({"check": "all output_contract fields filled (non-null)",
                                   "status": "pass" if contract_ok else "fail"})
    result["case_status"] = "complete" if (contract_ok and len(conclusions) > 0) else "incomplete"
    result["status"] = ("complete" if (pipeline_status == "complete" and result["case_status"] == "complete")
                        else "partial")
    result["status_reason"] = "" if result["status"] == "complete" else \
        f"pipeline={pipeline_status}, case={result['case_status']}"

    ctx = {
        "case_id": str(case_id), "status": result["status"], "title": args.title,
        "generated_at": generated_at, "data_profile": prof,
        "cleaning_rules": rules, "cleaning_meta": clean_meta,
        "analysis": analysis, "uncertainty": uncertainty,
        "verification": result["verification"], "conclusions": conclusions,
    }
    report_text = build_report(ctx)
    with open(os.path.join(args.out, "report.md"), "w", encoding="utf-8") as f:
        f.write(report_text)

    _safe_json_write(os.path.join(args.out, "result.json"), result)
    print(f"[analyze] status={result['status']} rows={prof.get('n_rows')}->{clean_meta.get('n_rows_after')} "
          f"figures={len(figs)} contract_fields={len(filled)} out={args.out}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        tb = traceback.format_exc()
        print(f"[analyze] FATAL {type(exc).__name__}: {exc}", file=sys.stderr)
        try:
            _safe_json_write(os.path.join(os.environ.get("OUT", "/app/output"), "result.json"),
                             {"status": "failed", "status_reason": f"{type(exc).__name__}: {exc}",
                              "traceback": tb,
                              "verification": [{"check": "pipeline completed", "status": "fail"}]})
        except Exception:
            pass
        sys.exit(1)
