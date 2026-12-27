"""Bounded local support verification, after all eligibility and source checks."""

from __future__ import annotations
import atexit
import json
import os
from pathlib import Path
import select
import sys
import subprocess
import threading
from chmemx.scripts.evidence_reader import CandidateReader

ROOT = Path(__file__).resolve().parent


class Verifier:
    """Serialize requests on a private non-network pipe. Errors never open a fallback."""

    def __init__(self):
        self.lock = threading.Lock()
        self.process = None
        self.peak_mib = 0
        self.cache_mib = 0

    def close(self):
        with self.lock:
            self._close()

    def _close(self):
        atexit.unregister(self.close)
        p, self.process = self.process, None
        if p is None:
            return
        try:
            p.stdin.close()
        except OSError:
            pass
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        p.stdout.close()

    def _response(self, timeout):
        stream = self.process.stdout
        if not select.select([stream], [], [], timeout)[0]:
            raise ValueError("CLAIM_TIMEOUT")
        line = stream.readline(1024)
        if not line or len(line) >= 1024:
            raise ValueError("CLAIM_WORKER_UNAVAILABLE")
        reply = json.loads(line)
        if type(reply) is not dict or reply.get("error"):
            raise ValueError("CLAIM_WORKER_FAILED")
        return reply

    def _start(self):
        # The trusted host sets this directory, never a question or an MCP argument.
        configured = os.environ.get("CHMEMX_CLAIM_HOME")
        home = (
            Path(configured)
            if configured
            else (Path.home() / "Library" / "Application Support" / "CHmemX" / "ClaimCheck")
        )
        if sys.platform != "darwin" or not home.is_absolute():
            raise ValueError("CLAIM_MODEL_UNAVAILABLE")
        python = home / "env/bin/python"
        model = home / "weights"
        if not python.is_file() or not model.is_dir():
            raise ValueError("CLAIM_MODEL_UNAVAILABLE")
        env = {
            k: os.environ[k]
            for k in ("HOME", "TMPDIR", "LANG", "LC_ALL", "PATH")
            if k in os.environ
        }
        self.process = subprocess.Popen(
            [str(python), "-IB", str(ROOT / "local_model.py"), str(model)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=str(ROOT),
            env=env,
            start_new_session=True,
        )
        atexit.register(self.close)
        if self._response(60) != {"ready": True}:
            raise ValueError("CLAIM_INITIALIZATION_FAILED")

    def pick(self, q, bodies):
        if not 1 <= len(bodies) <= 8 or any(len(b) > 16384 for b in bodies):
            return [], "window_exceeded"
        with self.lock:
            try:
                if self.process is None or self.process.poll() is not None:
                    self._close()
                    self._start()
                raw = json.dumps({"query": q, "bodies": bodies}, ensure_ascii=False)
                self.process.stdin.write(raw.encode() + b"\n")
                self.process.stdin.flush()
                result = self._response(35)
                self.peak_mib = max(self.peak_mib, result["peak_mib"])
                self.cache_mib = max(self.cache_mib, result["cache_mib"])
                ids = result.get("ids")
                status = result.get("status")
                if (
                    type(ids) is not list
                    or len(ids) > 3
                    or any(type(i) is not int or not 0 <= i < len(bodies) for i in ids)
                    or len(ids) != len(set(ids))
                    or status not in {"insufficient", "window_exceeded", "passages_selected"}
                    or bool(ids) != (status == "passages_selected")
                ):
                    raise ValueError("CLAIM_RESULT_INVALID")
                return ids, status
            except Exception:
                self._close()
                raise


class ClaimReader(CandidateReader):
    def __init__(self, index, verifier=None):
        super().__init__(index)
        self.verifier = verifier or Verifier()

    def allowed(self, query, current):
        permitted = super().allowed(query, current)
        if current and permitted - {current, None}:
            return set()
        return permitted

    def _rank_pointers(self, query, cwd, *, allowed_projects=None):
        r = super()._rank_pointers(query, cwd, allowed_projects=allowed_projects)
        # Recover low-scoring paraphrases, without opening any foreign record.
        if query.strip() and len(r["order"]) < 4:
            extra = [
                k
                for k in r["eligible"]
                if k not in r["order"] and (r["dense"].get(k, 0) >= 0.25 or r["bm"].get(k, 0) > 0)
            ]
            extra.sort(
                key=lambda k: (
                    -r["dense"].get(k, 0) - 0.25 * r["sparse"].get(k, 0),
                    -r["bm"].get(k, 0),
                    self.records[k]["key"],
                )
            )
            for rid in extra[: 4 - len(r["order"])]:
                r["order"].append(rid)
                r["fused"].setdefault(rid, 0.0)
        return r

    def recall(self, query, cwd, limit=5, association_limit=3, *, query_plan=None):
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("LIMIT_INVALID")
        if not self.source_checks:
            raise ValueError("SOURCE_CHECKS_REQUIRED")
        result = super().recall(query, cwd, 8, association_limit, query_plan=query_plan)
        if result["status"] != "OK":
            return result
        chosen = []
        candidates = [e for e in result["entries"] if e["source_freshness"]["current_use_allowed"]][
            :4
        ]
        exact = [e for e in candidates if e["key"].casefold() == query.strip().casefold()]
        if not self.allowed(query, result["current_project_id"]):
            status = "scope_conflict"
        elif len(exact) == 1 and not query_plan:
            chosen, status = exact, "key_lookup"
        elif not candidates or not query.strip():
            status = "insufficient"
        else:
            positions, status = self.verifier.pick(query, [entry["body"] for entry in candidates])
            if len(positions) > limit:
                status = "limit_insufficient"
            else:
                chosen = [candidates[i] for i in positions]
        result["entries"] = chosen
        ids = {e["id"] for e in chosen}
        links = []
        for e in result["associations"]:
            pointer = e["vector_pointer"]
            reasons = [v for v in pointer["association_reasons"] if v["primary_record_id"] in ids]
            if reasons and e["source_freshness"]["current_use_allowed"]:
                pointer.update(
                    association_reasons=reasons,
                    answer_support="navigation_only",
                    association_hops=min(v["hops"] for v in reasons),
                )
                links.append(e)
        result["associations"] = links
        result["needs_review"] = [
            {
                k: entry.get(k)
                for k in ("id", "key", "scope", "project_id", "class", "source_freshness")
            }
            for entry in result["needs_review"]
        ]
        result["retrieval"].update(
            method="local_claim_check",
            answer_support=status,
            raw_candidate_count=len(candidates),
            support_revision="r4",
            score_meaning="shortlist signal only, not confidence",
        )
        if "understanding" in result:
            result["understanding"]["answer_support"] = status
            for f in result["understanding"].get("facets", []):
                f["returned_candidate_ids"] = [k for k in f["returned_candidate_ids"] if k in ids]
        self.verify()
        # A local verifier may take longer than ranking. Confirm the selected
        # source bytes are still eligible before releasing any content.
        for entry in chosen + links:
            current = self.read(entry["id"])
            if not current["source_freshness"]["current_use_allowed"]:
                raise ValueError("CLAIM_SOURCE_CHANGED")
        return result
