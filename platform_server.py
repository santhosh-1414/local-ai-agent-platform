#!/usr/bin/env python3
"""Run a localhost-only, tenant-filtered AI assistant demo."""

from __future__ import annotations

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.request import urlopen

from run_local import ask_ollama, terms


ROOT = Path(__file__).resolve().parent
DOCUMENTS_PATH = ROOT / "data" / "documents.json"
MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5:1.5b")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
HOST = "127.0.0.1"
PORT = int(os.environ.get("AI_PLATFORM_PORT", "8080"))

# Fake local tokens for learning only. These are not real credentials.
# The caller supplies a token, never a tenant_id; the server derives the tenant.
DEMO_IDENTITIES = {
    "demo-token-airline-a": {"user_id": "demo-user-a", "tenant_id": "airline-a"},
    "demo-token-airline-b": {"user_id": "demo-user-b", "tenant_id": "airline-b"},
}


def load_documents() -> list[dict[str, Any]]:
    with DOCUMENTS_PATH.open(encoding="utf-8") as stream:
        rows = json.load(stream)
    if not isinstance(rows, list):
        raise ValueError("documents.json must contain a list")
    return rows


def retrieve_for_tenant(question: str, tenant_id: str,
                        documents: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Filter by server-derived tenant before ranking document relevance."""
    authorized = [doc for doc in documents if doc.get("tenant_id") == tenant_id]
    question_terms = terms(question)
    ranked: list[tuple[int, dict[str, Any]]] = []
    for document in authorized:
        content_terms = terms(f"{document.get('title', '')} {document.get('text', '')}")
        score = len(question_terms & content_terms)
        if score:
            ranked.append((score, document))
    ranked.sort(key=lambda item: (-item[0], item[1]["id"]))
    return [
        {"id": doc["id"], "title": doc["title"], "text": doc["text"]}
        for _, doc in ranked[:2]
    ]


class Handler(BaseHTTPRequestHandler):
    server_version = "LocalAIAgentPlatform/0.1"

    def send_json(self, status: int, payload: dict[str, Any]) -> None:
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(encoded)

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API name
        if self.path != "/health":
            self.send_json(404, {"error": "not_found"})
            return
        try:
            with urlopen(f"{OLLAMA_URL.rstrip('/')}/api/tags", timeout=3) as response:
                ollama_ready = response.status == 200
        except (URLError, TimeoutError):
            ollama_ready = False
        self.send_json(200 if ollama_ready else 503, {
            "status": "ready" if ollama_ready else "ollama_unavailable",
            "model": MODEL,
            "ollama_available": ollama_ready,
            "bind_address": HOST,
        })

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API name
        if self.path != "/query":
            self.send_json(404, {"error": "not_found"})
            return

        authorization = self.headers.get("Authorization", "")
        scheme, _, token = authorization.partition(" ")
        identity = DEMO_IDENTITIES.get(token) if scheme.lower() == "bearer" else None
        if identity is None:
            self.send_json(401, {"error": "unauthorized"})
            return

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
            if content_length < 1 or content_length > 16_384:
                self.send_json(413, {"error": "request_size_invalid"})
                return
            body = json.loads(self.rfile.read(content_length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
            self.send_json(400, {"error": "invalid_json"})
            return

        question = body.get("question") if isinstance(body, dict) else None
        if not isinstance(question, str) or not question.strip() or len(question) > 2_000:
            self.send_json(400, {"error": "question_must_be_1_to_2000_characters"})
            return

        tenant_id = identity["tenant_id"]
        documents = retrieve_for_tenant(question.strip(), tenant_id, load_documents())
        tool_call = {
            "name": "search_documents",
            "input": {"query": question.strip()},
            "tenant_id": tenant_id,
            "source_ids": [doc["id"] for doc in documents],
        }

        try:
            if not documents:
                answer = {
                    "answer": "I could not find supporting information in documents available to your organization, so I cannot answer from the current evidence.",
                    "citations": [],
                    "abstained": True,
                }
                model_called = False
                raw = {}
            else:
                answer, raw = ask_ollama(OLLAMA_URL, MODEL, question.strip(), documents)
                model_called = True
        except (RuntimeError, TimeoutError) as exc:
            self.send_json(502, {"error": "model_request_failed", "detail": str(exc)})
            return

        self.send_json(200, {
            "user_id": identity["user_id"],
            "tenant_id": tenant_id,
            "answer": answer["answer"],
            "citations": answer["citations"],
            "abstained": answer["abstained"],
            "model": MODEL,
            "model_called": model_called,
            "steps": 1,
            "tool_calls": [tool_call],
            "prompt_tokens": raw.get("prompt_eval_count"),
            "completion_tokens": raw.get("eval_count"),
        })

    def log_message(self, format: str, *args: Any) -> None:
        # Avoid logging request bodies, tokens, or questions.
        sys.stderr.write("%s - %s\n" % (self.address_string(), format % args))


def main() -> None:
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Local AI Agent Platform listening at http://{HOST}:{PORT}")
    print("Demo only: local mock tokens; fictional documents; read-only answers.")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping local platform...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
