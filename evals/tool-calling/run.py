"""Measure one model proposal per fixed case against the running demo's published tools."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from typing import Any

import httpx
from jsonschema import Draft202012Validator

from toollayer_contracts.adapters.openai_adapter import normalize_provider_arguments
from toollayer_openapi import analyze_document, load_document

CASES = Path(__file__).with_name("cases.jsonl")
SYSTEM = (
    "You handle support requests. Propose exactly one available tool call when its "
    "required inputs are known. Use only arguments supported by the request. "
    "If no available tool can satisfy the request or required information is missing, "
    "respond with exactly NO_TOOL and do not call a tool."
)
EXPLICIT = (
    " For each property that is optional in meaning, use null if the user did not specify "
    "its value. This applies inside request bodies too. Do not fill in defaults, notes or "
    "identifiers from your own assumptions. Map each requested action to the precise enum "
    "value. If a required identifier is unavailable, return NO_TOOL."
)
GATED = (
    " First check feasibility before writing arguments. Does one visible tool perform the"
    " requested action itself? Reading a record, assigning an owner, or writing a note"
    " cannot substitute for a different requested action. If no exact action is available,"
    " stop with NO_TOOL. Next check every required input with a non-nullable type: the"
    " request must identify its actual value. Never use examples, placeholders, or null"
    " for a missing identifier; stop with NO_TOOL instead. Finally, for each optional"
    " field, ask what words require this specific value. Without that evidence use null."
    " Any priority or any status means no restriction on that field. Context explaining"
    " an action is not text to save in a note. Keep resolved and closed distinct; if the"
    " required target is ambiguous, respond NO_TOOL. Output only the decision."
)
Catalog = dict[str, dict[str, Any]]


def load_catalog(client: httpx.Client, role: str) -> tuple[list[dict[str, Any]], Catalog]:
    response = client.get(
        "http://127.0.0.1:8082/v1/tools",
        headers={"x-toollayer-caller": "eval@example.org", "x-toollayer-roles": role},
    )
    response.raise_for_status()
    visible = response.json()["tools"]
    if not visible or any(
        (t["connector_key"], t["connector_version"]) != ("support-api", "0.1.0") for t in visible
    ):
        raise ValueError("start the seeded demo with support-api version 0.1.0")
    schemas = {t["tool_name"]: t["input_schema"] for t in visible}
    projection = client.get(
        "http://127.0.0.1:8080/admin/v1/connectors/support-api/versions/0.1.0/adapters/openai",
        headers={
            "x-toollayer-admin-token": os.getenv(
                "TOOLLAYER_ADMIN_TOKEN", "dev-admin-token-change-me"
            )
        },
    )
    projection.raise_for_status()
    tools = [t for t in projection.json()["tools"] if t["function"]["name"] in schemas]
    if {t["function"]["name"] for t in tools} != set(schemas):
        raise ValueError("some visible tools lack a provider projection")
    return tools, schemas


def score(
    case: dict[str, Any], choice: dict[str, Any], schemas: Catalog, tools: list[dict[str, Any]]
) -> dict[str, Any]:
    message = choice["message"]
    calls = message.get("tool_calls") or []
    name = None
    arguments_match = False
    projected_valid = False
    complete = choice["finish_reason"] in ("stop", "tool_calls")
    if len(calls) == 1:
        function = calls[0]["function"]
        name = function["name"]
        try:
            arguments = json.loads(function["arguments"])
        except (ValueError, TypeError):
            arguments = None
        if isinstance(arguments, dict) and name in schemas:
            projection = next(t["function"] for t in tools if t["function"]["name"] == name)
            projected_valid = Draft202012Validator(projection["parameters"]).is_valid(arguments)
            normalized = normalize_provider_arguments(schemas[name], arguments)
            arguments_match = (
                Draft202012Validator(schemas[name]).is_valid(normalized)
                and normalized == case["expected_arguments"]
            )

    abstained = not calls and (message.get("content") or "").strip() == "NO_TOOL"
    if case["expected_tool"] is None:
        selected = complete and abstained
        exact = selected
    else:
        selected = complete and name == case["expected_tool"]
        exact = selected and arguments_match
    return {
        "id": case["id"],
        "finish_reason": choice["finish_reason"],
        "content": message.get("content"),
        "calls": [call["function"] for call in calls],
        "projected_schema_valid": projected_valid if calls else None,
        "selection_correct": selected,
        "exact": exact,
    }


def summarize(cases: list[dict[str, Any]], results: list[dict[str, Any]]) -> dict[str, int]:
    callable_results = [
        result
        for case, result in zip(cases, results, strict=True)
        if case["expected_tool"] is not None
    ]
    abstentions = [
        result for case, result in zip(cases, results, strict=True) if case["expected_tool"] is None
    ]
    return {
        "cases": len(results),
        "responses_with_calls": sum(bool(r["calls"]) for r in results),
        "projected_schema_valid": sum(r["projected_schema_valid"] is True for r in results),
        "selection_correct": sum(r["selection_correct"] for r in results),
        "expected_calls": len(callable_results),
        "correct_tool": sum(r["selection_correct"] for r in callable_results),
        "correct_tool_and_arguments": sum(r["exact"] for r in callable_results),
        "expected_abstentions": len(abstentions),
        "correct_abstentions": sum(r["exact"] for r in abstentions),
        "exact": sum(r["exact"] for r in results),
    }


def replay(path: Path, case_file: Path, cases: list[dict[str, Any]]) -> None:
    report = json.loads(path.read_text())
    if report["case_sha256"] != hashlib.sha256(case_file.read_bytes()).hexdigest():
        raise ValueError("the case file differs from the recorded run")
    spec = CASES.parents[2] / "examples" / "support-api.openapi.yaml"
    analysis = analyze_document(load_document(spec.read_bytes(), filename=spec.name))
    schemas = {op.tool.tool_name: op.tool.input_schema for op in analysis.operations if op.tool}
    results = []
    for case, recorded in zip(cases, report["results"], strict=True):
        tools = report["catalogs"][case["role"]]
        visible = {t["function"]["name"]: schemas[t["function"]["name"]] for t in tools}
        choice = {
            "finish_reason": recorded["finish_reason"],
            "message": {
                "content": recorded["content"],
                "tool_calls": [{"function": call} for call in recorded["calls"]],
            },
        }
        result = score(case, choice, visible, tools)
        if result != recorded:
            raise ValueError(f"recorded score differs on case {case['id']}")
        results.append(result)
    totals = summarize(cases, results)
    if any(report[key] != value for key, value in totals.items()):
        raise ValueError("recorded totals differ from the recomputed scores")
    print(json.dumps(totals, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=CASES)
    parser.add_argument("--model", default="default_model")
    parser.add_argument("--model-url", default="http://127.0.0.1:19091/v1")
    parser.add_argument(
        "--instructions", choices=("baseline", "explicit", "gated"), default="baseline"
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path, help="run inference and save the responses")
    mode.add_argument("--replay", type=Path, help="rescore saved responses offline")
    args = parser.parse_args()
    prompt = SYSTEM + {"baseline": "", "explicit": EXPLICIT, "gated": GATED}[args.instructions]
    case_file = args.cases
    cases = [json.loads(line) for line in case_file.read_text().splitlines()]
    if len({case["id"] for case in cases}) != len(cases):
        raise ValueError("case IDs must be unique")
    if args.replay:
        replay(args.replay, case_file, cases)
        return
    results = []
    with httpx.Client(timeout=180, trust_env=False) as client:
        catalogs = {role: load_catalog(client, role) for role in sorted({c["role"] for c in cases})}
        for case in cases:
            tools, schemas = catalogs[case["role"]]
            if case["expected_tool"] is not None:
                Draft202012Validator(schemas[case["expected_tool"]]).validate(
                    case["expected_arguments"]
                )
            response = client.post(
                args.model_url.rstrip("/") + "/chat/completions",
                json={
                    "model": args.model,
                    "temperature": 0,
                    "seed": 42,
                    "max_tokens": 256,
                    "tools": tools,
                    "messages": [
                        {"role": "system", "content": prompt},
                        {"role": "user", "content": case["request"]},
                    ],
                },
            )
            response.raise_for_status()
            result = score(case, response.json()["choices"][0], schemas, tools)
            results.append(result)
            print(case["id"], "exact" if result["exact"] else "miss", flush=True)

    report = {
        "case_sha256": hashlib.sha256(case_file.read_bytes()).hexdigest(),
        "instructions": args.instructions,
        "system_prompt": prompt,
        "temperature": 0,
        "seed": 42,
        "max_tokens": 256,
        "catalogs": {role: tools for role, (tools, _) in catalogs.items()},
        **summarize(cases, results),
        "results": results,
    }
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
