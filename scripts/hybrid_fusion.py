"""Offline hybrid experiments on scoped index scores, not a source of answer authority."""

from __future__ import annotations

from heapq import nlargest
import math

POLICIES = ("rrf", "relative", "balanced", "guarded", "routed", "cascade", "fill", "selective")


def combine(
    policy, *, eligible, exact, sparse, bm, dense, keys, minimum, window, depth=20, hints=()
):
    """Fuse only admitted records. Missing/zero signals never receive a vote.

    Caller owns project selection and post-ranking freshness checks. Exact keys
    remain pinned. No model/score or embedding is read from outside the index.
    """
    if policy not in POLICIES:
        raise ValueError("UNKNOWN_FUSION")
    if not isinstance(depth, int) or isinstance(depth, bool) or not 1 <= depth <= 100:
        raise ValueError("INVALID_FUSION_DEPTH")
    anchors = exact & eligible
    best_s = max((sparse.get(k, 0.0) for k in eligible), default=0.0)
    best_d = max((dense.get(k, 0.0) for k in eligible), default=0.0)
    if policy in ("cascade", "fill", "selective"):
        # Two-stage recall. A lexical hit bearing real query evidence (or any
        # trusted hit for the fill control) keeps its place. A dense hit can
        # occupy a gap, but cannot evict an anchor. No cross-project rescue.
        selective = policy == "selective"
        threshold = max(0.17, best_s * (0.70 if selective else 0.5))
        keep = {k for k in eligible if sparse.get(k, 0) >= threshold}
        if policy == "cascade" and not (keep.intersection(hints) or anchors):
            policy = "guarded"
        else:
            tail, values = combine(
                "relative",
                eligible=eligible,
                exact=anchors,
                sparse=sparse,
                bm=bm,
                dense=dense,
                keys=keys,
                minimum=minimum,
                window=window,
                depth=depth,
            )
            head = sorted(keep | anchors, key=lambda k: (k not in anchors, -sparse.get(k, 0), k))
            # Head and tail have independent scores; expose both raw signals.
            for k in head:
                values.setdefault(k, 0.0)
            if selective:
                # Only use a close semantic cluster when adding results. A weak
                # query needs a clear winner, even when its relative score is 1.
                leaders = nlargest(2, (dense.get(k, 0) for k in eligible))
                runner = leaders[1] if len(leaders) > 1 else 0.0
                if best_d < 0.54 and best_d - runner < 0.10:
                    return head, values
                floor = max(minimum, best_d - min(0.04, window))
                tail = [k for k in tail if dense.get(k, 0) >= floor]
            return head + [k for k in tail if k not in keep and k not in anchors], values

    # A phrase selected by a curator is independent evidence. Only the
    # strongest lexical match can be pinned, and only on a real hint hit.
    pinned = set()
    if policy == "routed" and best_s >= 0.17:
        pinned = {k for k in hints if k in eligible and sparse.get(k) == best_s}
    if policy in ("guarded", "routed") and not (anchors or pinned):
        # Require a clear lead for a weak semantic match, or strong lexical
        # support. A relative score by itself can make even noise look perfect.
        def lead(channel):
            values = nlargest(2, (channel.get(k, 0) for k in eligible))
            return values[0] - (values[1] if len(values) > 1 else 0) if values else 0

        strong = best_s >= 0.43 and lead(sparse) >= 0.06
        if not strong and best_d < 0.56 and (best_d < max(minimum, 0.49) or lead(dense) < 0.08):
            return [], {}

    cutoff = max(minimum, best_d - window)
    if policy == "balanced":
        cutoff = max(cutoff, 0.56)
    admitted = anchors | {
        k
        for k in eligible
        if sparse.get(k, 0) >= max(0.17, best_s * 0.5) or dense.get(k, 0) >= cutoff
    }
    if not admitted:
        return [], {}

    def tie(k):
        return (keys[k], k)

    def weights(channel):
        ids = sorted(
            (k for k in admitted if channel.get(k, 0) > 0), key=lambda k: (-channel[k], *tie(k))
        )[:depth]
        if not ids:
            return {}
        if policy == "rrf":
            return {k: 1.0 / (60 + rank) for rank, k in enumerate(ids, 1)}
        peak = channel[ids[0]]
        low = channel[ids[-1]] if policy == "relative" else 0.0
        if peak == low:
            return dict.fromkeys(ids, 1.0)
        return {k: (channel[k] - low) / (peak - low) for k in ids}

    weighted = policy in ("balanced", "guarded", "routed")
    factors = (0.05, 0.05, 0.9) if weighted else (1, 1, 1)
    signals = list(zip(factors, map(weights, (sparse, bm, dense))))
    union = anchors.union(pinned, *(table for _, table in signals))
    fused = {k: sum(w * table.get(k, 0) for w, table in signals) for k in union}
    if not all(math.isfinite(v) for v in fused.values()):
        raise ValueError("INVALID_FUSION_SCORE")
    fraction = 0.8 if policy == "balanced" else 0.72 if weighted else 0
    floor = max(fused.values(), default=0.0) * fraction
    order = sorted(
        (k for k in union if k in anchors or k in pinned or fused[k] >= floor),
        key=lambda k: (
            k not in anchors,
            k not in pinned,
            -fused[k],
            -dense.get(k, 0),
            -sparse.get(k, 0),
            *tie(k),
        ),
    )
    return order, fused
