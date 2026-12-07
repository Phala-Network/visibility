"""Offline checks of spec.py and of the claims' data. Run: python3 -m unittest discover -s tools"""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spec

CLAIMS, REPOS = spec.load()


class Model(unittest.TestCase):
    def test_the_committed_model_is_valid_and_its_pages_are_current(self):
        self.assertEqual(spec.problems(CLAIMS, REPOS), [])

    def test_every_subject_has_a_claim(self):
        used = {claim["id"].split("/")[0] for claim in CLAIMS["claims"]}
        self.assertEqual(used, set(CLAIMS["subjects"]))


class Rules(unittest.TestCase):
    def broken(self, change):
        claims = copy.deepcopy(CLAIMS)
        change(claims["claims"][0])
        return [p for p in spec.problems(claims, REPOS) if "out of date" not in p]

    def test_rules(self):
        self.assertTrue(self.broken(lambda c: c.update(level="proven")))
        self.assertTrue(self.broken(lambda c: c.update(id="Gateway/X")))
        self.assertTrue(self.broken(lambda c: c.update(extra=1)))
        self.assertTrue(self.broken(lambda c: c.update(evidence=[])))
        self.assertTrue(self.broken(lambda c: c.update(level="cryptographic", check=[])))
        self.assertTrue(self.broken(lambda c: c.update(limits=["See gateway/no-such-claim."])))
        self.assertTrue(self.broken(lambda c: c.update(id=CLAIMS["claims"][1]["id"])))

    def test_a_url_is_not_read_as_a_claim_id(self):
        self.assertEqual(self.broken(lambda c: c["evidence"].append("https://example.com/gateway/blob/x")), [])

    def test_code_that_reaches_protected_data_must_be_public(self):
        repos = copy.deepcopy(REPOS)
        repos["repos"].append({"repository": "x/y", "group": "g", "source": "closed", "tcb": True, "role": "r"})
        self.assertTrue(any("not public" in p for p in spec.problems(CLAIMS, repos)))


if __name__ == "__main__":
    unittest.main()
