#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Presentation layer for computed scientific-analysis results.

No statistical estimate is calculated here. This module only formats the result
object produced by analyze.py, keeping numerical computation and reporting separate.
"""
import json
import math
import os
import sys


def fmt(value, digits=8):
    if value is None:
        return "not computed"
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return "not finite"
        if value == 0:
            return "0"
        return f"{value:.{digits}g}"
    return str(value)


def p_fmt(value):
    if value is None:
        return "not computed"
    if isinstance(value, (int, float)) and math.isfinite(value):
        if value == 0:
            return "numerical underflow"
        if value == sys.float_info.min:
            return "<2.225074e-308 (underflow)"
        return f"{value:.6e}"
    return str(value)


def effect_text(effect):
    if not effect:
        return "not available"
    return ", ".join(f"{key}={fmt(value, 7)}" for key, value in effect.items())


def group_results(result):
    comparison = result.get("analysis", {}).get("group_comparison", {})
    return [(column, item) for column, item in comparison.items()
            if not str(column).startswith("_") and isinstance(item, dict)]


def key_findings(result):
    tested, significant, not_significant, undefined = [], [], [], []
    for column, item in group_results(result):
        if item.get("status") != "ok":
            undefined.append({"variable": column, "reason": item.get("reason")})
            continue
        tested.append(column)
        entry = {"variable": column, "method": item.get("method"),
                 "raw_p": item.get("p_value"),
                 "bh_p": item.get("p_adjusted_bh_across_variables"),
                 "effect_size": item.get("effect_size")}
        adjusted = item.get("significant_bh_across_variables")
        is_significant = item.get("significant") if adjusted is None else adjusted
        (significant if is_significant else not_significant).append(entry)
    regression = result.get("analysis", {}).get("regression", {})
    regression_summary = None
    if regression:
        regression_summary = {key: regression.get(key) for key in
                              ("status", "target", "n", "r_squared", "adjusted_r_squared",
                               "residual_se", "overall_f", "overall_p", "rank", "condition_number")}
    strongest = {}
    for target, items in result.get("analysis", {}).get("target_correlations", {}).items():
        valid = [(column, item) for column, item in items.items() if item.get("pearson_r") is not None]
        valid.sort(key=lambda pair: -abs(pair[1]["pearson_r"]))
        strongest[target] = [{"variable": column, **item} for column, item in valid[:3]]
    return {"group_outcomes_tested": len(tested), "bh_significant": significant,
            "bh_not_significant": not_significant, "not_applicable": undefined,
            "regression": regression_summary, "strongest_target_correlations": strongest}


def executive_summary(result):
    if result.get("status") in ("failed", "blocked"):
        return result.get("summary") or result.get("status_reason") or "Analysis could not be completed."
    profile = result.get("data_profile", {})
    meta = result.get("cleaning", {}).get("meta", {})
    findings = key_findings(result)
    parts = [f"Analysed {profile.get('n_rows')} raw rows and {profile.get('n_cols')} columns; "
             f"{meta.get('n_rows_after')} rows remained under the declared cleaning policy."]
    tested = findings["group_outcomes_tested"]
    if tested:
        sig = findings["bh_significant"]
        names = ", ".join(item["variable"] for item in sig[:5])
        parts.append(f"{len(sig)} of {tested} tested outcomes remained significant after "
                     f"cross-variable Benjamini–Hochberg correction" +
                     (f": {names}." if names else "."))
    regression = findings.get("regression") or {}
    if regression.get("r_squared") is not None:
        parts.append(f"The in-sample OLS R² for {regression.get('target')} was "
                     f"{fmt(regression.get('r_squared'))} (adjusted R²={fmt(regression.get('adjusted_r_squared'))}, "
                     f"n={regression.get('n')}); this is not an out-of-sample performance estimate.")
    duplicates = [rule for rule in result.get("cleaning", {}).get("rules", [])
                  if rule.get("rule") in ("keep_duplicates", "drop_duplicates")]
    if duplicates:
        rule = duplicates[0]
        count = rule.get("n_duplicates", rule.get("rows_dropped"))
        action = "retained" if rule["rule"] == "keep_duplicates" else "removed by explicit request"
        parts.append(f"{count} exact-duplicate rows were identified and {action}.")
    return " ".join(parts)


def _source_text(result):
    source = result.get("dataset", {}).get("source")
    if isinstance(source, (dict, list)):
        return json.dumps(source, ensure_ascii=False)
    return str(source)


def build_rich_report(result):
    plan = result.get("analysis_plan", {})
    profile = result.get("data_profile", {})
    meta = result.get("cleaning", {}).get("meta", {})
    findings = key_findings(result)
    lines = [f"# {result.get('title', 'Scientific data analysis report')}\n\n",
             f"- **Case:** `{result.get('case_id')}`\n",
             f"- **Status:** `{result.get('status')}`; case status: `{result.get('case_status')}`\n",
             f"- **Generated:** {result.get('generated_at')}\n",
             "- **Precision:** tables are formatted for readability; `result.json` and `statistics.json` retain full computed precision.\n\n",
             "## Executive summary\n\n", executive_summary(result) + "\n\n",
             "## Task and analysis plan\n\n",
             "| item | value |\n|---|---|\n",
             f"| Data source | `{_source_text(result)}` |\n",
             f"| Recognised structure | {plan.get('schema_inference', {}).get('family', 'generic tabular')} |\n",
             f"| Group / target | {plan.get('group_column')} / {plan.get('target_column')} |\n",
             f"| Alpha | {plan.get('alpha')} |\n",
             f"| Requested contract fields | {len(result.get('contract_mapping', []))} |\n",
             f"| Task requirements | {json.dumps(plan.get('task_requirements', []), ensure_ascii=False)} |\n",
             f"| Missing / duplicates | {meta.get('missing_policy')} / {meta.get('duplicates_policy')} |\n\n",
             f"**Independence:** {plan.get('independence_assumption')}\n\n",
             "## Data quality and cleaning impact\n\n",
             "| raw rows | cleaned rows | raw columns | duplicate rows in raw input | figure files |\n",
             "|---:|---:|---:|---:|---:|\n",
             f"| {profile.get('n_rows')} | {meta.get('n_rows_after')} | {profile.get('n_cols')} | "
             f"{profile.get('n_duplicated_rows')} | {len([f for f in result.get('analysis', {}).get('visualizations', []) if f.get('path')])} |\n\n",
             "### Rules actually applied\n\n"]
    for rule in result.get("cleaning", {}).get("rules", []):
        lines.append(f"- `{rule.get('rule')}`: {json.dumps(rule, ensure_ascii=False)}\n")
    comparisons = group_results(result)
    if comparisons:
        lines.extend(["\n## Group comparisons\n\n",
                      "Significance in the summary table uses the BH-adjusted omnibus p-value across variables. "
                      "Post-hoc adjustments are within each variable.\n\n",
                      "| variable | method | statistic | raw p | BH p | effect size | BH significant |\n",
                      "|---|---|---:|---:|---:|---|---|\n"])
        for column, item in comparisons:
            if item.get("status") != "ok":
                lines.append(f"| {column} | not applicable | {item.get('reason')} | — | — | — | — |\n")
                continue
            statistic = f"{item.get('statistic_name')}={fmt(item.get('statistic'))}"
            significant = item.get("significant_bh_across_variables")
            lines.append(f"| {column} | {item.get('method')} | {statistic} | {p_fmt(item.get('p_value'))} | "
                         f"{p_fmt(item.get('p_adjusted_bh_across_variables'))} | {effect_text(item.get('effect_size'))} | {fmt(significant)} |\n")
        lines.extend(["\n### Descriptive statistics by group\n\n",
                      "| variable | group | n | mean | std | median | Q1 | Q3 |\n",
                      "|---|---|---:|---:|---:|---:|---:|---:|\n"])
        for column, item in comparisons:
            for group, stats in (item.get("descriptive") or {}).items():
                lines.append(f"| {column} | {group} | {stats.get('n')} | {fmt(stats.get('mean'))} | "
                             f"{fmt(stats.get('std'))} | {fmt(stats.get('median'))} | {fmt(stats.get('q1'))} | {fmt(stats.get('q3'))} |\n")
        lines.extend(["\n### Assumption audit\n\n",
                      "| variable | Shapiro p by group | median-centred Levene p | method consequence |\n",
                      "|---|---|---:|---|\n"])
        for column, item in comparisons:
            shapiro = item.get("normality_shapiro") or {}
            shapiro_text = "; ".join(f"{group}: {p_fmt(value.get('p'))}" for group, value in shapiro.items()) or "not assessable"
            levene = item.get("levene") or {}
            lines.append(f"| {column} | {shapiro_text} | {p_fmt(levene.get('p'))} | {item.get('method')} |\n")
        posthoc_rows = []
        for column, item in comparisons:
            for post in item.get("posthoc") or []:
                if post.get("significant"):
                    posthoc_rows.append((column, item, post))
        lines.append("\n### Significant post-hoc differences\n\n")
        if posthoc_rows:
            lines.extend(["| variable | pair | adjusted p | method/correction |\n|---|---|---:|---|\n"])
            for column, item, post in posthoc_rows:
                lines.append(f"| {column} | {post.get('pair')} | {p_fmt(post.get('p_adjusted'))} | "
                             f"{item.get('posthoc_method')} / {post.get('correction')} |\n")
        else:
            lines.append("No adjusted pairwise comparison met the declared alpha, or pairwise testing was not applicable.\n")
    descriptive = result.get("analysis", {}).get("descriptive", {})
    if descriptive:
        lines.extend(["\n## Overall descriptive statistics\n\n",
                      "| variable | n | mean | std | median | min | max |\n",
                      "|---|---:|---:|---:|---:|---:|---:|\n"])
        for column, item in descriptive.items():
            lines.append(f"| {column} | {item.get('n')} | {fmt(item.get('mean'))} | {fmt(item.get('std'))} | "
                         f"{fmt(item.get('median'))} | {fmt(item.get('min'))} | {fmt(item.get('max'))} |\n")
    target_correlations = result.get("analysis", {}).get("target_correlations", {})
    if target_correlations:
        lines.extend(["\n## Associations with the target\n\n",
                      "| target | predictor | n | Pearson r (BH p) | Spearman rho (BH p) |\n",
                      "|---|---|---:|---:|---:|\n"])
        for target, items in target_correlations.items():
            ordered = sorted(items.items(), key=lambda pair: -abs(pair[1].get("pearson_r") or -1))
            for column, item in ordered:
                lines.append(f"| {target} | {column} | {item.get('n')} | {fmt(item.get('pearson_r'))} "
                             f"({p_fmt(item.get('pearson_p_adjusted_bh'))}) | {fmt(item.get('spearman_rho'))} "
                             f"({p_fmt(item.get('spearman_p_adjusted_bh'))}) |\n")
    regression = result.get("analysis", {}).get("regression", {})
    if regression:
        lines.extend(["\n## Regression\n\n",
                      f"Status `{regression.get('status')}`; n={regression.get('n')}; rank={regression.get('rank')}; "
                      f"R²={fmt(regression.get('r_squared'))}; adjusted R²={fmt(regression.get('adjusted_r_squared'))}; "
                      f"residual SE={fmt(regression.get('residual_se'))}; overall p={p_fmt(regression.get('overall_p'))}; "
                      f"condition number={fmt(regression.get('condition_number'))}.\n\n",
                      "| term | estimate | standard error | p | 95% CI low | 95% CI high |\n",
                      "|---|---:|---:|---:|---:|---:|\n"])
        for coefficient in regression.get("coefficients") or []:
            lines.append(f"| {coefficient.get('term')} | {fmt(coefficient.get('estimate'))} | "
                         f"{fmt(coefficient.get('std_error'))} | {p_fmt(coefficient.get('p_value'))} | "
                         f"{fmt(coefficient.get('ci_low'))} | {fmt(coefficient.get('ci_high'))} |\n")
        lines.append(f"\nResidual diagnostics: {json.dumps(regression.get('residual_normality'), ensure_ascii=False)}. "
                     "OLS describes observational association and does not identify causal effects.\n")
    figures = [item for item in result.get("analysis", {}).get("visualizations", []) if item.get("path")]
    if figures:
        lines.extend(["\n## Figures\n\n", "| file | type | variables | n |\n|---|---|---|---:|\n"])
        for figure in figures:
            variables = figure.get("variable") or f"{figure.get('x')} / {figure.get('y')}"
            lines.append(f"| [{figure.get('path')}]({figure.get('path')}) | {figure.get('type')} | {variables} | {figure.get('n', figure.get('n_rows_input'))} |\n")
        lines.append(f"\n![Primary analysis figure]({figures[0].get('path')})\n")
    lines.extend(["\n## Conclusions\n\n"])
    for conclusion in result.get("conclusions", []):
        lines.append(f"- {conclusion}\n")
    lines.append("\n## Uncertainty and limitations\n\n")
    uncertainty = result.get("uncertainty") or ["No additional limitation was recorded; the declared model assumptions still apply."]
    for item in uncertainty:
        lines.append(f"- {item}\n")
    lines.append("\n## Contract coverage\n\n| field | mapped result | status |\n|---|---|---|\n")
    for item in result.get("contract_mapping", []):
        lines.append(f"| {item.get('field')} | {item.get('target')} | {'mapped' if item.get('mapped') else 'unmapped'} |\n")
    lines.append("\n## Verification\n\n")
    for item in result.get("verification", []):
        lines.append(f"- [{item.get('status')}] {item.get('check')}\n")
    lines.extend(["\n## Reproducibility\n\n",
                  "The evidence paths below are relative to `/app/output/` unless absolute.\n\n",
                  f"```json\n{json.dumps(result.get('evidence'), ensure_ascii=False, indent=2)}\n```\n"])
    return "".join(lines)


def main(argv=None):
    """Re-render report.md after a documented, legitimate result.json edit."""
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="/app/output")
    args = parser.parse_args(argv)
    result_path = os.path.join(args.out, "result.json")
    with open(result_path, encoding="utf-8") as handle:
        result = json.load(handle)
    result.pop("independent_validation", None)
    result.get("evidence", {}).pop("independent_validation", None)
    with open(os.path.join(args.out, "report.md"), "w", encoding="utf-8") as handle:
        handle.write(build_rich_report(result))
    return 0


if __name__ == "__main__":
    main()