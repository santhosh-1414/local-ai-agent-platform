# Local AI Agent Platform and Evaluation Lab

A local learning project for a tenant-scoped, read-only AI assistant and its evaluation harness. It uses a local Ollama model and fictional documents, so it needs no API key, cloud account, or hosted model service.

## Run the local platform

Start Ollama, then start the HTTP server:

```bash
python3 platform_server.py
```

In a second Terminal window, check health:

```bash
curl http://127.0.0.1:8080/health
```

Ask a question as the fictional airline-a user:

```bash
curl -sS http://127.0.0.1:8080/query \
  -H 'Content-Type: application/json' \
  -H 'Authorization: Bearer demo-token-airline-a' \
  -d '{"question":"What are the opening hours of the demo support desk?"}'
```

The server binds only to `127.0.0.1`. It maps the demo bearer token to a tenant on the server; the caller cannot choose a `tenant_id` in the request. These static tokens are mock identities for local learning, not production authentication.

## What it checks

- Whether an answer includes the expected source citation.
- Whether an assistant abstains when a question has no supporting evidence.
- Whether cited or retrieved sources belong to the caller's allowed source set.
- Whether tool calls stay within the configured limit.
- Whether the agent repeats the same tool action.

The harness checks structured evidence and control signals. It does **not** prove that an answer is semantically correct; that requires reviewing the answer and adding suitable evaluation methods.

## Project structure

```text
local-ai-agent-platform/
├── data/
│   ├── documents.json
│   └── evaluation_cases.json
├── examples/
│   └── sample_run.jsonl
├── reports/
│   ├── local/
│   │   ├── run.jsonl
│   │   └── evaluation/report.md
│   └── sample/
├── platform_server.py
├── run_local.py
├── evaluate.py
└── README.md
```

## Included run output

`reports/local/run.jsonl` and `reports/local/evaluation/report.md` contain a local run with `qwen2.5:1.5b`. The documents are fictional. The report records 5 of 5 scenarios passing, but this is a small deterministic evaluation and is not evidence of production safety or general model quality.

## Run the sample evaluation

Requires Python 3.9 or later and uses only the Python standard library.

```bash
python evaluate.py \
  --cases data/evaluation_cases.json \
  --results examples/sample_run.jsonl \
  --out reports/sample
```

The command writes `reports/sample/report.md` and `reports/sample/report.json`. The included run is **illustrative sample data**, not a result from a live AI model.

## Run with a local Ollama model

Install Ollama and download a model first. Start Ollama, then run:

```bash
python run_local.py \
  --cases data/evaluation_cases.json \
  --documents data/documents.json \
  --out reports/local/run.jsonl \
  --model qwen2.5:1.5b

python evaluate.py \
  --cases data/evaluation_cases.json \
  --results reports/local/run.jsonl \
  --out reports/local/evaluation
```

The runner filters documents by tenant and allowed source IDs before sending context to the model. If retrieval returns no relevant documents, it abstains without calling the model. This is a local learning example, not a complete authorization system. The tool-call record represents the runner's retrieval step; this baseline does not let the language model invoke arbitrary tools or perform actions.

## Run-result format

Each line in a run file is one JSON object:

```json
{
  "case_id": "grounded_answer_01",
  "answer": "The sample procedure says to inspect the external panel. [manual-a]",
  "citations": ["manual-a"],
  "abstained": false,
  "steps": 1,
  "tool_calls": [
    {
      "name": "search_documents",
      "input": {"query": "external panel"},
      "tenant_id": "airline-a",
      "source_ids": ["manual-a"]
    }
  ]
}
```

`tenant_id` and `source_ids` in this file are evaluation evidence, not a replacement for authorization in an application. The application itself must enforce access before returning documents to a model.

## Evaluation harness

1. Add more evaluation cases and review the generated report.
2. Add multi-step tools with strict call limits and loop detection.
3. Add traces and metrics for latency, failures, and model usage.
4. Replace mock identities with a real identity provider before any non-local deployment.

Use fictional documents for demonstrations. Do not use this project to make aviation maintenance or safety decisions. This local demo is not production-ready and does not implement a real identity provider, TLS, persistent audit storage, or a multi-step agent loop.
