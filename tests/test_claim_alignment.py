import unittest
from chmemx.claim.relations import argument_shift, accept


class AlignedCases(unittest.TestCase):
    def test_unchanged_head_does_not_override_replaced_modifier(self):
        self.assertTrue(
            argument_shift("青坪的塑料盒交付后交给谁？", "青坪的铁皮盒交付后交给老何。")
        )
        self.assertFalse(
            argument_shift("青坪的铁皮盒交付后交给谁？", "青坪的铁皮盒交付后交给老何。")
        )
        self.assertFalse(
            argument_shift("青坪的材料每周何时送到码头？", "青坪的材料每周一早上送到码头。")
        )
        self.assertFalse(argument_shift("这次到岗怎么走？", "内部培训的员工前往左侧大厅。"))

    def test_evidence_agreement_is_conditioned_on_the_right_object(self):
        self.assertFalse(accept((False, True, False, False), 6, 4, 2, 1))
        self.assertFalse(accept((False, False, False, False), 6, 4, 2, -2))
        self.assertFalse(accept((True, False, False, False), 6, 2, 2, 1))
        self.assertTrue(accept((False, False, True, False), 3, 1, -1.25, -0.75))
        self.assertTrue(accept((False, False, False, True), 3, 0.75, -1.5, 0))
