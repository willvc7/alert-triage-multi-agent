"""審核校驗遇到任何亂七八糟的 JSON 都只能回傳問題代碼，不能丟出例外。"""

import copy
import random
import unittest

from tests.fakes import good_review
from triage.review import validate_review
from triage.source import SOURCE

JUNK = [None, "", [], {}, 0, 1.5, True, ["A01"], {"x": 1}, "G1", "D1", "一起查", [None], [[]], {"type": [], "target": {}}]


class ValidatorNeverRaises(unittest.TestCase):
    def test_random_corruption(self):
        rng = random.Random(7)
        for _ in range(1500):
            review = copy.deepcopy(good_review())
            for _ in range(rng.randint(1, 3)):
                entry = rng.choice(review["alerts"])
                entry[rng.choice(["id", "category", "group", "next_action", "evidence_ids", "evidence"])] = rng.choice(JUNK)
                if rng.random() < 0.1:
                    review["warnings"] = rng.choice(JUNK)
            self.assertIsInstance(validate_review(review, SOURCE), list)


if __name__ == "__main__":
    unittest.main()