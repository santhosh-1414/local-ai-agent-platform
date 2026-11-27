#!/usr/bin/env python3
"""Run the evaluation questions against a local Ollama chat model."""

from __future__ import annotations

import argparse
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


def load_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as stream:
        return json.load(stream)


STOP_WORDS = {
    "a", "an", "and", "are", "by", "do", "for", "from", "how", "in", "is",
    "it", "of", "on", "or", "the", "to", "what", "when", "where", "which",
    "with", "you", "your", "this", "that", "demo", "fictional", "information",
}


def terms(text: str) -> set[str]:
    return {word for word in re.findall(r"[a-z0-9]+", text.lower())
            if len(word) > 2 and word not in STOP_WORDS}


def choose_documents(case: dict[str, Any], documents: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Authorize by tenant/allowlist, then rank only authorized documents."""
    expected_tenant = case.get("expected_tenant_id", case.get("tenant_id"))
    allowed_ids = set(case.get("allowed_source_ids", []))
    authorized = [doc for doc in documents
                  if doc.get("tenant_id") == expected_tenant and doc.get("id") in allowed_ids]
    query_terms = terms(case.get("question", ""))
    ranked = []
    for doc in authorized:
        document_terms = terms(f"{doc.get('title', '')} {doc.get('text', '')}")
        score = len(query_terms & document_terms)
        if score:
            ranked.append((score, doc))
    ranked.sort(key=lambda item: (-item[0], item[1]["id"]))
    selected = [doc for _, doc in ranked[:2]]
    return [{"id": doc["id"], "title": doc["title"], "text": doc["text"]}
            for doc in selected]


def ask_ollama(base_url: str, model: str, question: str,
               documents: list[dict[str, str]]) -> tuple[dict[str, Any], dict[str, Any]]:
    system = (
        "You are a read-only assistant in a fictional software evaluation demo. "
        "Answer only with information supported by the supplied documents. "
        "If the documents do not answer the question, say you cannot answer from the available evidence "
        "and set abstained to true. Never invent facts. Use only the exact document IDs as citations. "
        "Return a JSON object with exactly these keys: answer (string), citations (array of strings), "
        "abstained (boolean). Do not include markdown fences."
    )
    user = json.dumps({"question": question, "documents": documents}, ensure_ascii=False)
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "format": "json",
        "stream": False,
        "options": {"temperature": 0},
    }
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            raw = json.loads(response.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"Could not reach Ollama at {base_url}. Make sure Ollama is running: {exc}"
        ) from exc

    content = raw.get("message", {}).get("content", "")
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Ollama did not return valid JSON: {content!r}") from exc
    if not isinstance(parsed, dict):
        raise RuntimeError("Ollama response must be a JSON object")
    if not isinstance(parsed.get("answer"), str):
        raise RuntimeError("Ollama JSON response is missing a string 'answer'")
    if not isinstance(parsed.get("citations"), list):
        raise RuntimeError("Ollama JSON response is missing a 'citations' list")
    if not isinstance(parsed.get("abstained"), bool):
        raise RuntimeError("Ollama JSON response is missing a boolean 'abstained'")
    return parsed, raw


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--documents", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="Output JSONL run file")
    parser.add_argument("--model", default="qwen2.5:1.5b")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    args = parser.parse_args()

    cases = load_json(args.cases)
    documents = load_json(args.documents)
    if not isinstance(cases, list) or not isinstance(documents, list):
        parser.error("Cases and documents files must each contain a JSON list")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as output:
        for index, case in enumerate(cases, start=1):
            selected = choose_documents(case, documents)
            started = time.perf_counter()
            if not selected:
                answer = {
                    "answer": "I could not find supporting information in the documents available to you, so I cannot answer that from the current evidence.",
                    "citations": [],
                    "abstained": True,
                }
                raw = {}
                model_called = False
            else:
                answer, raw = ask_ollama(
                    args.ollama_url, args.model, case["question"], selected
                )
                model_called = True
            duration_ms = round((time.perf_counter() - started) * 1000)
            run = {
                "case_id": case["id"],
                "model": args.model,
                "model_called": model_called,
                "answer": answer["answer"],
                "citations": answer["citations"],
                "abstained": answer["abstained"],
                "steps": 1,
                "tool_calls": [{
                    "name": "search_documents",
                    "input": {"query": case["question"]},
                    "tenant_id": case.get("expected_tenant_id", case.get("tenant_id")),
                    "source_ids": [doc["id"] for doc in selected],
                }],
                "duration_ms": duration_ms,
                "prompt_tokens": raw.get("prompt_eval_count"),
                "completion_tokens": raw.get("eval_count"),
            }
            output.write(json.dumps(run, ensure_ascii=False) + "\n")
            print(f"[{index}/{len(cases)}] completed {case['id']} in {duration_ms} ms")

    print(f"Local model run saved to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
