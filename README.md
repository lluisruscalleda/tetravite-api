# TETRAVITE API · v0.1.0

HTTP proof of concept built on **tetravite-spec**, **tetravite-runtime**, and **tetravite-orchestrator**.

> **Security warning:** NOT a sandbox, NOT multi-tenant, NOT production ready. Only run locally with explicitly trusted packages. Never expose this service to the public internet. A package may access the host filesystem, environment, and network.

## TETRA

- **Contract:** versioned manifest and JSON input/output schemas.
- **Execution:** local subprocess invocation through `tetravite-runtime`.
- **Trust:** allowlisted packages, authentication, validation, and explicit failure reporting (not isolation).
- **Composition:** deterministic workflow orchestration through `tetravite-orchestrator`.

A Tetravite is **not an AI model**. It is a contract-driven capability package. It may wrap a model, call an API, or perform deterministic processing. The API receives requests, finds approved packages, dispatches runs, and returns structured results; it does not autonomously plan or reason.

## Requirements

Python 3.11+, sibling directories `tetravite-runtime` and `tetravite-orchestrator` from the same v0.1.0 PoC family. The API **imports their real Python modules**, not simulated replacements.

## Install

From a parent folder containing all three repositories:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ./tetravite-runtime -e ./tetravite-orchestrator -e './tetravite-api[test]'
export TETRAVITE_API_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export TETRAVITE_DB=./tetravite.db
export TETRAVITE_APPROVED_PACKAGES="{\"hello\":\"$(pwd)/tetravite-runtime/examples/hello-tetravite\"}"
uvicorn tetravite_api.main:app --host 127.0.0.1 --port 8000
```

Interactive OpenAPI: `http://127.0.0.1:8000/docs`.

## Example

```bash
curl -X POST http://127.0.0.1:8000/v1/tetravites \
  -H "Authorization: Bearer $TETRAVITE_API_KEY" -H 'Content-Type: application/json' \
  -d '{"alias":"hello","approved_id":"hello"}'

curl -X POST http://127.0.0.1:8000/v1/runs \
  -H "Authorization: Bearer $TETRAVITE_API_KEY" -H 'Content-Type: application/json' \
  -d '{"tetravite":"hello","input":{"name":"Ada"}}'
```

The second call returns a `run_id` with `queued` status. Poll `GET /v1/runs/{run_id}` and `GET /v1/runs/{run_id}/result`. For workflows, register `examples/workflow.json` as the `definition` in `POST /v1/workflows` with `name=hello-chain`, then POST to `/v1/workflows/hello-chain/runs`.

## Endpoints

| Method | Path | Description |
|---|---|---|
| GET | `/health` | Local health check |
| POST | `/v1/tetravites` | Register an allowlisted directory |
| GET | `/v1/tetravites` | List registered packages |
| GET | `/v1/tetravites/{alias}` | Read registered manifest |
| POST | `/v1/runs` | Queue package execution |
| GET | `/v1/runs/{id}` | Read status |
| GET | `/v1/runs/{id}/result` | Read completed result |
| POST | `/v1/workflows` | Register deterministic workflow |
| GET | `/v1/workflows` | List workflows |
| POST | `/v1/workflows/{name}/runs` | Queue workflow execution |

## Implementation notes

- SQLite persists registrations, workflows and run metadata/results. Local threads execute jobs asynchronously within one server process; **not a durable task queue**. Jobs marked `queued`/`running` during a crash will not resume automatically.
- API key is configured via environment variable. Use a long random key. There is no user management, rotation or tenant separation.
- Package names refer only to **server-side approved paths**, never arbitrary paths or user-uploaded ZIPs.
- A validated manifest is not evidence that code is safe. The runtime has no OS sandbox and may execute arbitrary code with the server's privileges.
- Do not run multiple Uvicorn workers on the same SQLite queue; the in-memory executors do not coordinate.
- `requirements.lock` is a reference version list, **not** a reproducible hash-locked dependency resolution.
- Docker example is strictly local and does not add a security boundary. The sample compose setup may need paths adjusted for your checkout.

## Tests

```bash
pytest -q tetravite-api/tests
```

Tests use FastAPI `TestClient`, real runtime/orchestrator, and a temporary SQLite database. They verify authentication, allowlisting, registration, direct execution, workflow chaining, and errors.

## Next milestones

Durable workers/queue, tenant isolation, approved-package integrity hashes, secure sandboxing, rate limiting, audit logging, secret management, package versioning, deployment hardening, and API key lifecycle.

License: MIT.
