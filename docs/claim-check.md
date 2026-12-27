# Local claim checks

[简体中文](zh-CN/claim-check.md) · [Retrieval](semantic.md)

Use this optional mode when a question needs specific evidence, such as a
deadline for one type of order. A passage about shipping dates may be a poor
answer to a question about payment. Ordinary recall remains available for
browsing, locating a key or exploring historical context.

## Set up the optional worker

Install CHmemX from this checkout with the [normal installation steps](../README.md).
The worker runs locally on Apple silicon with Metal. The main Python package
does not install MLX, download a model or start a network service. Without this
worker, ordinary searches still work.

Use a trusted, absolute, user-owned location. The default on macOS is
`~/Library/Application Support/CHmemX/ClaimCheck`. To use another directory, set
`CHMEMX_CLAIM_HOME` in the environment that launches CHmemX. A query cannot
choose an executable or change the model directory.

The example below is for a fresh directory and Python 3.12. If the directory
already exists, check its contents and the manifest before reusing it.

```sh
export CHMEMX_CLAIM_HOME="$HOME/Library/Application Support/CHmemX/ClaimCheck"
python3.12 -m venv "$CHMEMX_CLAIM_HOME/env"
"$CHMEMX_CLAIM_HOME/env/bin/python" -m pip install 'mlx-lm==0.32.2' 'mlx==0.33.0' 'tokenizers==0.23.3'
mkdir -p "$CHMEMX_CLAIM_HOME/weights"
```

Download only the four files in the [pinned manifest](../src/chmemx/claim/weights.json)
from the [model snapshot](https://huggingface.co/mlx-community/Qwen3.5-4B-4bit/tree/0e7ffd5c629ef7719d4cbc04069232580bfa9d9c)
into `weights/` as ordinary files. Account for about 3 GB for the model, plus
its runtime. Keep unrelated files and symlinks out of that directory. The
worker verifies the file set and SHA-256 digests before loading. It accepts
no custom model code. Keep the environment, weights and memory store outside
the source checkout.

## Ask a question

For MCP, add `verify_claim: true` to the existing recall arguments. CLI and
MCP still require a caller-understood query plan. Missing plans, requests to
clarify and abstentions stop before model loading. For example, save this
synthetic plan as `plan.json` in a test project.

```json
{
  "version": 1,
  "query": "When do sealed samples ship?",
  "goal": "Find the shipping deadline for sealed samples",
  "decision": "search",
  "entities": ["samples"],
  "constraints": ["sealed"],
  "facets": []
}
```

```sh
chmemx --store /absolute/test-store --cwd /absolute/test-project --agent-id source-one \
  recall 'When do sealed samples ship?' --query-plan plan.json --verify-claim
```

For a semantic store, the public service builds a separate derived
`index-claim-r4.json` on the first verified query. It embeds short rules with
their conditions and splits long ones only at the token window. Ordinary
recall keeps its sentence index. Rebuilding one does not replace the other.
The store HEAD, model and chunking recipe protect against stale vector reuse.
Use the same `--model-dir` as the rest of your service when using a dense store.

The reader compares up to four current passages and may select up to three.
The subprocess receives the original question and those passages over a
private pipe. It cannot create a record or grant approval. It exits after
60 seconds of inactivity. The first request incurs model loading cost.

Read `retrieval.answer_support` before citing anything.

- `passages_selected` gives a shortlist. Check scope, source and conditions
  against the original question. Associations are for navigation only.
- `insufficient` gives no usable evidence. It cannot establish a negative answer.
- `scope_conflict`, `limit_insufficient` and `window_exceeded` indicate a project,
  result budget or context limit. Resolve that issue before relying on the result.
- A worker error is reported explicitly. The service will not fall back to an
  unverified answer. Older lessons without a current source cannot answer
  current-fact queries in this mode.

## Save a structured fact

For MCP upload, supply one of `value` or `fact` alongside the usual key and source.
A fact contains `subject`, `attribute`, `value` and optionally `conditions`.
Use a separate key for each independent rule. The renderer produces one
human-readable body for the existing validation, retry, signature and review
path. If signing, sign the normal payload containing the rendered string in
`value`. Python callers can use `chmemx.scripts.fact_fields.render(fact)`.
Do not place credentials, raw conversations or private material in examples.
