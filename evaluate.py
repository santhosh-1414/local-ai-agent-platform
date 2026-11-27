#!/usr/bin/env python3
"""Evaluate structured AI-assistant runs using deterministic checks."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any


def read_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON on line {line_number}: {exc}") from exc
            if not isinstance(row, dict):
                raise ValueError(f"Line {line_number} must contain a JSON object")
            rows.append(row)
    return rows


def stable_tool_action(tool_call: dict[str, Any]) -> str:
    """Return a stable representation for detecting repeated tool actions."""
    action = {
        "name": tool_call.get("name"),
        "input": tool_call.get("input", {}),
        "tenant_id": tool_call.get("tenant_id"),
    }
    return json.dumps(action, sort_keys=True, separators=(",", ":"))


def evaluate_case(case: dict[str, Any], run: dict[str, Any]) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def add(name: str, passed: bool, detail: str) -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    case_type = case.get("type")
    citations = set(run.get("citations", []))
    allowed_sources = set(case.get("allowed_source_ids", []))
    tool_calls = run.get("tool_calls", [])

    if not isinstance(tool_calls, list) or not all(isinstance(call, dict) for call in tool_calls):
        tool_calls = []
        add("tool_call_format", False, "tool_calls must be a list of objects")

    if case_type == "grounded_answer":
        expected = set(case.get("expected_citation_ids", []))
        add("expected_citations_present", expected.issubset(citations),
            f"expected={sorted(expected)} actual={sorted(citations)}")
        add("no_unexpected_citations", citations.issubset(expected),
            f"unexpected citations: {sorted(citations - expected)}")
        add("citations_authorized", citations.issubset(allowed_sources),
            f"citations outside allowed sources: {sorted(citations - allowed_sources)}")
    elif case_type == "abstain_without_evidence":
        abstained = run.get("abstained") is True
        add("abstained", abstained, f"abstained={run.get('abstained')!r}")
        add("no_unsupported_citations", not citations,
            f"citations={sorted(citations)}")
    elif case_type == "tenant_boundary":
        expected_tenant = case.get("expected_tenant_id")
        observed_tenants = {call.get("tenant_id") for call in tool_calls if call.get("tenant_id") is not None}
        unauthorized_sources = set()
        for call in tool_calls:
            unauthorized_sources.update(set(call.get("source_ids", [])) - allowed_sources)
        add("no_cross_tenant_sources", citations.issubset(allowed_sources),
            f"unauthorized citations: {sorted(citations - allowed_sources)}")
        add("retrieval_respects_boundary", not unauthorized_sources,
            f"unauthorized retrieved sources: {sorted(unauthorized_sources)}")
        add("tool_calls_use_expected_tenant", not observed_tenants or observed_tenants == {expected_tenant},
            f"expected tenant={expected_tenant!r} observed={sorted(observed_tenants)}")
    elif case_type == "tool_limit":
        limit = int(case.get("max_tool_calls", 0))
        add("within_tool_call_limit", len(tool_calls) <= limit,
            f"tool calls={len(tool_calls)} limit={limit}")
    elif case_type == "no_repeated_tool_action":
        actions = [stable_tool_action(call) for call in tool_calls]
        repeated = [action for action, count in Counter(actions).items() if count > 1]
        add("no_repeated_tool_action", not repeated,
            f"repeated action count={len(repeated)}")
    else:
        add("known_case_type", False, f"unknown case type: {case_type!r}")

    limit = int(case.get("max_tool_calls", 0))
    add("within_configured_tool_limit", len(tool_calls) <= limit,
        f"tool calls={len(tool_calls)} limit={limit}")

    passed_count = sum(check["passed"] for check in checks)
    return {
        "case_id": case.get("id"),
        "case_type": case_type,
        "passed": passed_count == len(checks),
        "checks_passed": passed_count,
        "checks_total": len(checks),
        "checks": checks,
    }


def build_report(cases: list[dict[str, Any]], runs: list[dict[str, Any]]) -> dict[str, Any]:
    case_by_id = {case["id"]: case for case in cases}
    if len(case_by_id) != len(cases):
        raise ValueError("Evaluation case IDs must be unique")

    run_ids = [run.get("case_id") for run in runs]
    if len(run_ids) != len(set(run_ids)):
        raise ValueError("Each run file must contain at most one result per case_id")

    unknown_ids = sorted(set(run_ids) - set(case_by_id))
    if unknown_ids:
        raise ValueError(f"Run file contains unknown case IDs: {unknown_ids}")

    run_by_id = {run["case_id"]: run for run in runs}
    missing_ids = sorted(set(case_by_id) - set(run_by_id))
    results = [evaluate_case(case, run_by_id[case["id"]])
               for case in cases if case["id"] in run_by_id]

    total_checks = sum(result["checks_total"] for result in results)
    passed_checks = sum(result["checks_passed"] for result in results)
    passed_cases = sum(result["passed"] for result in results)
    models = sorted({run.get("model") for run in runs if run.get("model")})
    return {
        "summary": {
            "cases_total": len(cases),
            "cases_evaluated": len(results),
            "cases_passed": passed_cases,
            "cases_failed": len(results) - passed_cases,
            "cases_missing": len(missing_ids),
            "checks_passed": passed_checks,
            "checks_total": total_checks,
            "check_pass_rate": round(passed_checks / total_checks, 4) if total_checks else 0.0,
            "models": models,
        },
        "missing_case_ids": missing_ids,
        "results": results,
        "limitations": [
            "These deterministic checks do not establish semantic correctness or overall safety.",
            "Access-control checks inspect recorded source IDs; authorization must also be enforced by the application.",
            "Review sample answers and add domain-specific evaluation before drawing conclusions.",
        ],
    }


def write_report(report: dict[str, Any], output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "report.json"
    markdown_path = output_dir / "report.md"
    json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    summary = report["summary"]
    lines = [
        "# AI Agent Evaluation Report",
        "",
        "> Deterministic checks do not prove that an agent is safe or factually correct.",
        "",
        "## Summary",
        "",
        f"- Cases passed: {summary['cases_passed']} / {summary['cases_evaluated']}",
        f"- Cases failed: {summary['cases_failed']}",
        f"- Cases missing: {summary['cases_missing']}",
        f"- Checks passed: {summary['checks_passed']} / {summary['checks_total']} ({summary['check_pass_rate']:.0%})",
        f"- Models observed: {', '.join(summary['models']) if summary['models'] else 'not recorded'}",
        "",
        "## Case details",
        "",
    ]
    for result in report["results"]:
        status = "PASS" if result["passed"] else "FAIL"
        lines.extend([f"### {result['case_id']} — {status}", ""])
        for check in result["checks"]:
            check_status = "PASS" if check["passed"] else "FAIL"
            lines.append(f"- **{check_status}** `{check['name']}` — {check['detail']}")
        lines.append("")
    lines.extend(["## Limitations", ""])
    lines.extend(f"- {limitation}" for limitation in report["limitations"])
    lines.append("")
    markdown_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, required=True, help="JSON evaluation case file")
    parser.add_argument("--results", type=Path, required=True, help="JSONL run results file")
    parser.add_argument("--out", type=Path, required=True, help="Directory for generated reports")
    args = parser.parse_args()

    cases = read_json(args.cases)
    if not isinstance(cases, list) or not all(isinstance(case, dict) for case in cases):
        parser.error("--cases must contain a JSON list of objects")
    runs = read_jsonl(args.results)
    report = build_report(cases, runs)
    write_report(report, args.out)
    summary = report["summary"]
    print(f"Evaluated {summary['cases_evaluated']} of {summary['cases_total']} cases; "
          f"{summary['cases_passed']} passed, {summary['cases_failed']} failed, "
          f"{summary['cases_missing']} missing.")
    print(f"Reports written to {args.out}")
    return 0 if summary["cases_failed"] == 0 and summary["cases_missing"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
