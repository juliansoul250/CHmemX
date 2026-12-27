"""Controlled examples for a pure, opt-in fusion scorer. No external providers."""

import unittest
from chmemx.scripts import hybrid_fusion as rank


class TestFusion(unittest.TestCase):
    def combine(self, mode, sparse, bm, dense, exact=(), eligible=("ink", "lamp", "tray")):
        return rank.combine(
            mode,
            eligible=set(eligible),
            exact=set(exact),
            sparse=sparse,
            bm=bm,
            dense=dense,
            keys={r: r for r in eligible},
            minimum=0.50,
            window=0.08,
        )

    def test_zero_bm25_is_not_a_vote_and_strong_dense_is_not_vetoed(self):
        order, scores = self.combine(
            "rrf", {"ink": 0.3}, {"ink": 0, "lamp": 0}, {"lamp": 0.85, "ink": 0}
        )
        self.assertCountEqual(["ink", "lamp"], order)
        self.assertEqual(scores["ink"], scores["lamp"])
        self.assertNotIn("tray", order)

    def test_out_of_scope_key_and_irrelevant_noise_cannot_win(self):
        for policy in rank.POLICIES:
            order, _ = self.combine(
                policy, {"ink": 0.04, "foreign": 0.95}, {}, {"ink": 0.12}, ["foreign"]
            )
            self.assertEqual([], order)

    def test_key_anchor_is_first_even_with_stronger_distractors(self):
        for policy in rank.POLICIES:
            order, _ = self.combine(
                policy, {"lamp": 0.5, "ink": 0.18}, {"lamp": 4}, {"lamp": 0.99}, ["ink"]
            )
            self.assertEqual("ink", order[0])

    def test_singleton_constant_channel_and_ties_are_stable(self):
        for policy in rank.POLICIES:
            order, scores = self.combine(policy, {}, {}, {"lamp": 0.8, "ink": 0.8})
            self.assertEqual(["ink", "lamp"], order)
            self.assertGreater(scores["lamp"], 0)

    def test_weak_rank_cannot_force_a_result(self):
        for policy in rank.POLICIES:
            order, _ = self.combine(policy, {"ink": 0.09}, {"ink": 2.4}, {"ink": 0.11})
            self.assertEqual([], order)

    def test_fill_keeps_the_lexical_head_and_adds_semantic_recall(self):
        order, _ = self.combine("fill", {"ink": 0.23}, {"lamp": 2}, {"lamp": 0.89})
        self.assertEqual(["ink", "lamp"], order)

    def test_confidence_requires_absolute_evidence_not_relative_rank(self):
        order, _ = self.combine("guarded", {"ink": 0.23}, {"ink": 10}, {"ink": 0.52, "lamp": 0.50})
        self.assertEqual([], order)
        order, _ = self.combine("guarded", {}, {}, {"lamp": 0.53, "ink": 0.27})
        self.assertEqual(["lamp"], order)

    def test_reject_unknown_strategy_and_invalid_depth(self):
        with self.assertRaisesRegex(ValueError, "UNKNOWN_FUSION"):
            self.combine("bogus", {}, {}, {})
        with self.assertRaisesRegex(ValueError, "INVALID_FUSION_DEPTH"):
            rank.combine(
                "rrf",
                eligible=set(),
                exact=set(),
                sparse={},
                bm={},
                dense={},
                keys={},
                minimum=0.5,
                window=0.08,
                depth=False,
            )

    def test_selective_rejects_ambiguous_tail_but_keeps_dense_rescue(self):
        order, _ = self.combine("selective", {}, {}, {"lamp": 0.53, "ink": 0.51})
        self.assertFalse(order)
        order, _ = self.combine(
            "selective", {"tray": 0.24, "ink": 0.17}, {}, {"ink": 0.67, "lamp": 0.80}
        )
        self.assertEqual(["tray", "ink", "lamp"], order)
        order, _ = self.combine(
            "selective", {"tray": 0.25, "ink": 0.17}, {}, {"ink": 0.67, "lamp": 0.80}
        )
        self.assertEqual(["tray", "lamp"], order)
