"""Public behavior on fictitious facts, no connection to the user's store."""

import unittest
import tempfile
from pathlib import Path
from chmemx.scripts import evidence, fact_fields


class EvidenceContract(unittest.TestCase):
    def test_a_missing_or_replaced_model_is_not_a_lexical_fallback(self):
        import importlib.util

        if not all(importlib.util.find_spec(n) for n in ("onnxruntime", "numpy", "tokenizers")):
            self.skipTest("Optional semantic runtime is not installed")
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(ValueError, "EVIDENCE_MODEL"):
                evidence.PairScorer(Path(temp))
            (Path(temp) / "model.onnx").write_bytes(b"not weights")
            with self.assertRaisesRegex(ValueError, "EVIDENCE_MODEL"):
                evidence.PairScorer(Path(temp))

    def test_pool_supplements_an_existing_hit_without_promoting_faint_noise(self):
        order = evidence.supplement(
            ["v"],
            {"v": 0.64, "z": 0.52, "n": 0.09, "out": 0.88},
            {"v": 0.50, "z": 0.14},
            {"v", "z", "n"},
        )
        self.assertEqual(["v", "z"], order)
        self.assertFalse(evidence.supplement([], {"v": 0.22}, {"v": 0.14}, {"v"}))

    def test_unit_and_event_mismatch_blocks_plausible_neighbors(self):
        for query, fact in [
            ("能装多少公斤？", "这辆车最多装十二箱。"),
            ("一次能带几件行李？", "行李要提前两小时交运。"),
            ("When is my refund credited?", "An application must be filed within three days."),
            ("交货后多久收款？", "必须五天内完成交货。"),
            ("How much does a booking cost?", "Bookings are kept for ten days."),
            ("货架温度多少度？", "仓库的货架容量为300件。"),
            ("最长可以保管几天？", "半小时以内办理登记。"),
        ]:
            with self.subTest(query=query):
                self.assertTrue(evidence.missing_evidence(query, fact))

    def test_grounded_units_and_conditions_remain_eligible(self):
        for query, fact in [
            ("能装多少公斤？", "建议装载上限为 30 kg。"),
            ("一次能带几件行李？", "每人携带三件行李。"),
            ("When is my refund credited?", "退款在 2 个工作日内到账。"),
            ("寄件费用多少钱？", "寄件免费。"),
            ("冷柜保持在多少度？", "The cabinet must stay at -2 °C."),
            ("发票该怎么填？", "发票抬头应写全称。"),
        ]:
            with self.subTest(query=query):
                self.assertFalse(evidence.missing_evidence(query, fact))

    def test_structured_value_has_to_supply_the_requested_unit(self):
        text = "对象: 账单\n属性: 手续费\n内容: 5元\n条件: 逾期超过三天"
        self.assertTrue(evidence.missing_evidence("手续费几天到账？", text))
        self.assertFalse(evidence.missing_evidence("手续费多少元？", text))

    def test_fact_survives_storage_normalization_without_guessing_conditions(self):
        import unicodedata

        fact = dict(
            subject="Guest tickets",
            attribute="Limit",
            value="two per visitor",
            conditions="weekdays",
        )
        self.assertEqual(
            fact, fact_fields.parse(unicodedata.normalize("NFKC", fact_fields.render(fact)))
        )
        self.assertIsNone(fact_fields.parse("Free text: only one per guest"))

    def test_partial_passages_cannot_collectively_supply_a_missing_unit(self):
        class FictitiousHighScores:
            @staticmethod
            def score(pairs):
                return [8.0] * len(pairs)

        entries = [
            dict(key="rule." + str(i), id=i, body=body, vector_pointer={})
            for i, body in enumerate(("Keep the file for two weeks.", "Deliver to the front desk."))
        ]
        kept, status = evidence.choose(
            ["What is the cost and how many weeks can I keep it?"],
            entries,
            FictitiousHighScores(),
            3,
        )
        self.assertEqual(([], "insufficient"), (kept, status))

    def test_conditions_do_not_transfer_to_another_period_or_variant(self):
        for query, body in [
            ("周六上课的学生在哪里集合？", "周五上课的学生在大厅集合。"),
            ("周末去哪个窗口？", "仅限工作日到一号窗口办理。"),
            ("德语版哪个人签收？", "中文版由小宁签收，德语版另行规定。"),
            ("Where is the Saturday delivery made?", "周三到正门送货。"),
            ("V3.4 的导出规则是什么？", "版本 v3.3 可以直接导出。"),
            (
                "公开版是否必须写明地址？",
                "对象：内部版\n属性：地址\n内容：必须填写\n条件：仅限内部版",
            ),
        ]:
            with self.subTest(query=query):
                self.assertTrue(evidence.missing_evidence(query, body))
        for query, body in [
            ("周五几点关门？", "星期五十七点关门。"),
            ("工作日几点开门？", "周一到周五上午十点开门。"),
            ("How many days for the refund?", "三天以内原路退款。"),
            ("温度是多少度？", "二十六度。"),
            ("哪几份材料需要签字？", "申请书需要签字。"),
        ]:
            with self.subTest(query=query):
                self.assertFalse(evidence.missing_evidence(query, body))
