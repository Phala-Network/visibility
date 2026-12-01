"""Offline checks of live.py. Run: python3 -m unittest discover -s tools"""
import datetime
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import live

A, B, C = "a" * 64, "b" * 64, "c" * 64
WORKLOADS = {"demo": {
    "domains": {"demo.usw9-aa.example.com": "usw9-aa", "demo.usw9-bb.example.com": "usw9-bb"},
    "accepted": ["demo/2026-12-02"], "accepted_version": 3,
    "releases": {"demo/2026-12-01": {"usw9-aa": A, "usw9-bb": A}, "demo/2026-12-02": {"usw9-aa": B, "usw9-bb": C}},
}}


def session(host, compose_hash, verifier=live.VERIFIER):
    return {"verifier_id": verifier, "endpoint": f"https://{host}", "upstream_name": "phala-1",
            "claims": {"extra": {"compose_hash": compose_hash, "canonical_model_id": "demo/model"}}}


class Classify(unittest.TestCase):
    def status(self, host, compose_hash):
        row = live.classify(session(host, compose_hash), WORKLOADS)
        return row["status"], row["release"]

    def test_accepted(self):
        self.assertEqual(self.status("demo.usw9-aa.example.com", B), ("accepted", "demo/2026-12-02"))

    def test_a_published_but_unlisted_release_is_not_accepted(self):
        self.assertEqual(self.status("demo.usw9-aa.example.com", A), ("not-accepted", "demo/2026-12-01"))

    def test_another_cvms_hash_does_not_count(self):
        self.assertEqual(self.status("demo.usw9-aa.example.com", C), ("unknown", None))

    def test_unknown_and_missing_hashes(self):
        self.assertEqual(self.status("demo.usw9-aa.example.com", "d" * 64), ("unknown", None))
        self.assertEqual(self.status("demo.usw9-aa.example.com", None), ("unknown", None))

    def test_untracked(self):
        self.assertEqual(self.status("other.example.com", B), ("untracked", None))


class Compare(unittest.TestCase):
    def test_report(self):
        document = {"sessions": [session("demo.usw9-aa.example.com", B), session("other.example.com", B),
                                 session("demo.usw9-aa.example.com", A, verifier="private-ai-verifier/chutes/v1")]}
        now = datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc)
        got = live.compare(document, WORKLOADS, "https://gateway.example.com", now)
        self.assertEqual(got["schema"], live.SCHEMA)
        self.assertEqual(got["observed_at"], "2026-12-01T00:00:00Z")
        self.assertEqual(got["counts"], {"accepted": 1, "not-accepted": 0, "unknown": 0, "untracked": 1})
        self.assertEqual(got["no_session"], ["demo/usw9-bb"], "a tracked CVM the gateway has no session for is listed")
        self.assertEqual(len(got["sessions"]), 2, "other verifiers' sessions are not Phala CVMs")


if __name__ == "__main__":
    unittest.main()
