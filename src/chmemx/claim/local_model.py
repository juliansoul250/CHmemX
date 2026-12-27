"""MLX inference on a fixed local snapshot. Inputs flow over a private pipe only."""

from __future__ import annotations
from pathlib import Path
import copy
import hashlib
import json
import os
import sys
import select
import math

if __package__:
    from .protocol import PREFIX, format_case, decode, safe
    from .criteria import CHECK
    from .subject import OBJECT
    from .relations import relationship, accept
    from .conditions import AUDIT
else:
    # The dedicated MLX interpreter runs this file in isolated mode.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from protocol import PREFIX, format_case, decode, safe
    from criteria import CHECK
    from subject import OBJECT
    from relations import relationship, accept
    from conditions import AUDIT


def validate(root):
    lock = json.loads(Path(__file__).with_name("weights.json").read_text())
    if root.is_symlink() or set(p.name for p in root.iterdir()) != set(lock["files"]):
        raise ValueError("MODEL_SNAPSHOT_INVALID")
    for name, expected in lock["files"].items():
        p = root / name
        if p.is_symlink() or not p.is_file():
            raise ValueError("MODEL_FILE_INVALID")
        h = hashlib.sha256()
        with p.open("rb") as file:
            for chunk in iter(lambda: file.read(2**22), b""):
                h.update(chunk)
        if h.hexdigest() != expected:
            raise ValueError("MODEL_DIGEST_MISMATCH")


class LocalModel:
    def __init__(self, root):
        validate(root)
        import mlx.core as mx
        from mlx_lm.utils import load_model
        from tokenizers import Tokenizer

        mx.set_memory_limit(6 << 30)
        mx.set_cache_limit(256 << 20)
        self.mx = mx
        self.tokenizer = Tokenizer.from_file(str(root / "tokenizer.json"))
        model, _ = load_model(root, trust_remote_code=False)
        self.lm = model.language_model
        self.symbols = list("012345678,") + ["<|im_end|>"]
        self.ids = [self.encode(t)[0] for t in self.symbols]
        if any(len(self.encode(t)) != 1 for t in self.symbols):
            raise ValueError("INVALID_TOKEN_MAPPING")
        # Only the public, constant instruction is reusable. Every query gets a
        # different cache. Do not share prompts, answers or project data.
        cache = self.lm.make_cache()
        self.lm.model(mx.array([self.encode(PREFIX)]), cache=cache)
        mx.eval([item.state for item in cache])
        self.prefix_cache = cache
        self.check_cache = self.instruction_cache(CHECK)
        self.audit_cache = self.instruction_cache(AUDIT)
        self.focus = self.instruction_cache(OBJECT)

    def instruction_cache(self, prompt):
        cache = self.lm.make_cache()
        text = "<|im_start|>system\n" + prompt + "<|im_end|>\n<|im_start|>user\n"
        self.lm.model(self.mx.array([self.encode(text)]), cache=cache)
        self.mx.eval([item.state for item in cache])
        return cache

    def encode(self, s):
        return self.tokenizer.encode(s, add_special_tokens=False).ids

    def logits(self, tokens, cache):
        mx = self.mx
        while len(tokens) > 256:
            self.lm.model(mx.array([tokens[:256]]), cache=cache)
            mx.eval([item.state for item in cache])
            tokens = tokens[256:]
        last = self.lm.model(mx.array([tokens]), cache=cache)[:, -1:, :]
        layer = (
            self.lm.model.embed_tokens.as_linear
            if self.lm.args.tie_word_embeddings
            else self.lm.lm_head
        )
        return layer(last)[0, 0, self.ids].astype(mx.float32).tolist()

    def support(self, question, bodies, cache):
        text = (
            "资料："
            + safe(bodies)
            + "\n问题："
            + safe(question)
            + "\n证据是否足够？<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
        )
        logits = self.logits(self.encode(text), copy.deepcopy(cache))
        margin = logits[1] - logits[0]
        if not math.isfinite(margin):
            raise ValueError("MODEL_OUTPUT_INVALID")
        return margin

    def select(self, question, bodies):
        tokens = self.encode(format_case(question, bodies))
        if len(tokens) > 2048:
            return dict(ids=[], status="window_exceeded")
        cache = copy.deepcopy(self.prefix_cache)
        logits = self.logits(tokens, cache)
        if not all(math.isfinite(v) for v in logits):
            raise ValueError("MODEL_OUTPUT_INVALID")
        n = len(bodies)
        digit = max(range(1, n + 1), key=logits.__getitem__)
        delta = logits[digit] - logits[0]
        if delta <= 0:
            return dict(ids=[], status="insufficient")
        digits = [digit]
        while len(digits) < min(n, 3):
            more = self.logits([self.ids[digits[-1]]], cache)
            if more[9] <= more[10]:
                break
            nxt = self.logits([self.ids[9]], cache)
            idx = max(range(n + 1), key=nxt.__getitem__)
            if not idx or idx in digits:
                break
            digits.append(idx)
        ids = decode(",".join(str(x) for x in digits), n)
        # Second call sees only proposed passages, not ranks, labels or the first answer.
        passages = [bodies[i] for i in ids]
        proof = self.support(question, passages, self.check_cache)
        if proof < -1.75:
            return dict(ids=[], status="insufficient")
        features = relationship(question, passages)
        audit = self.support(question, passages, self.audit_cache)
        if features[3]:
            focus = 0.0
        else:
            match = (
                "问题："
                + safe(question)
                + "\n证据："
                + safe(passages)
                + "\n对象与限定是否相符（相符1，偷换或缺失0）？<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"
            )
            logits = self.logits(self.encode(match), copy.deepcopy(self.focus))
            focus = logits[1] - logits[0]
            if not math.isfinite(focus):
                raise ValueError("MODEL_OUTPUT_INVALID")
        if not accept(features, delta, proof, audit, focus):
            return dict(ids=[], status="insufficient")
        return dict(ids=ids, status="passages_selected")


def serve():
    os.environ.update(
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        TOKENIZERS_PARALLELISM="false",
    )
    model = LocalModel(Path(sys.argv[1]))
    print('{"ready":true}', flush=True)
    while select.select([sys.stdin], [], [], 60)[0]:
        line = sys.stdin.readline()
        if not line:
            return
        try:
            payload = json.loads(line)
            result = model.select(payload["query"], payload["bodies"])
            peak = model.mx.get_peak_memory()
            if peak > 6 << 30:
                raise MemoryError("VERIFIER_MEMORY_BUDGET")
            result["peak_mib"] = peak >> 20
            result["cache_mib"] = model.mx.get_cache_memory() >> 20
            del payload, line
            print(json.dumps(result, allow_nan=False), flush=True)
        except Exception:
            print('{"error":"MODEL_CALL_FAILED"}', flush=True)


if __name__ == "__main__":
    serve()
