"""Optional evidence-aware reader. Uses the normal v3 project and provenance checks."""

from . import retrieval_v3 as v3
from . import evidence


class CandidateReader(v3.Retriever):
    def __init__(self, index):
        super().__init__(index, fusion="relative")

    def _rank_pointers(self, query, cwd, *, allowed_projects=None):
        scores = super()._rank_pointers(query, cwd, allowed_projects=allowed_projects)
        scores["order"] = evidence.supplement(
            scores["order"], scores["dense"], scores["sparse"], scores["eligible"]
        )
        if self.encoder is None and not scores["order"]:
            # Lexical-only stores can have good body matches with a small
            # normalized score. Positive BM25 hits still need the same gate.
            terms = (rid for rid in scores["eligible"] if scores["bm"].get(rid, 0) > 0)
            scores["order"] = sorted(
                terms, key=lambda rid: (-scores["bm"][rid], self.records[rid]["key"], rid)
            )[:3]
        for rid in scores["order"]:
            scores["fused"].setdefault(rid, 0.0)
        return scores


class EvidenceReader(CandidateReader):
    """Question-sensitive mode. Historical lessons and loose associations cannot answer."""

    def __init__(self, index, model_dir):
        super().__init__(index)
        self.scorer = evidence.PairScorer(model_dir)

    def allowed(self, query, current):
        allowed = super().allowed(query, current)
        if current and allowed - {current, None}:
            return set()
        return allowed

    def recall(self, query, cwd, limit=5, association_limit=3, *, query_plan=None):
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("LIMIT_INVALID")
        if not self.source_checks:
            raise ValueError("SOURCE_CHECKS_REQUIRED")
        # The original question determines the maximum project scope for every facet.
        result = super().recall(query, cwd, max(6, limit), association_limit, query_plan=query_plan)
        if result["status"] != "OK":
            return result
        info = result["retrieval"]
        questions = [query]
        if query_plan:
            questions += [f["query"] for f in query_plan["facets"] if f["query"] != query]
        candidates = [
            row for row in result["entries"] if row["source_freshness"]["current_use_allowed"]
        ]
        if not self.allowed(query, result["current_project_id"]):
            chosen, outcome = [], "scope_conflict"
        else:
            chosen, outcome = evidence.choose(questions, candidates, self.scorer, limit)
        chosen_ids = {row["id"] for row in chosen}
        result["entries"] = chosen
        # An association is navigation only. It must originate from a retained result.
        associated = []
        for row in result["associations"]:
            pointer = row["vector_pointer"]
            reasons = [
                x for x in pointer["association_reasons"] if x["primary_record_id"] in chosen_ids
            ]
            if reasons and row["source_freshness"]["current_use_allowed"]:
                pointer["association_reasons"] = reasons
                pointer["association_hops"] = min(x["hops"] for x in reasons)
                pointer["answer_support"] = "navigation_only"
                associated.append(row)
        result["associations"] = associated
        result["needs_review"] = [
            {k: r.get(k) for k in ("id", "key", "scope", "project_id", "class", "source_freshness")}
            for r in result["needs_review"]
        ]
        info.update(
            method="evidence",
            answer_support=outcome,
            current_candidates=len(candidates),
            evidence_model=evidence.MODEL,
            evidence_revision=evidence.REVISION,
            score_meaning="model ranking signal, not a probability or proof",
        )
        if "understanding" in result:
            result["understanding"]["answer_support"] = outcome
            for facet in result["understanding"].get("facets", []):
                facet["returned_candidate_ids"] = [
                    rid for rid in facet["returned_candidate_ids"] if rid in chosen_ids
                ]
        self.verify()
        return result
