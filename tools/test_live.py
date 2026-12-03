"""Offline checks of live.py. Run: python3 -m unittest discover -s tools"""
import datetime
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import live

A, B, C = "a" * 64, "b" * 64, "c" * 64
WORKLOADS = {"demo": {
    "domains": {"demo.usw9-aa.example.com": "usw9-aa", "demo.usw9-bb.example.com": "usw9-bb"},
    "accepted": ["demo/2026-12-02"], "accepted_sequence": 3, "enforce": False,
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


class LoadModels(unittest.TestCase):
    def clone(self, tmp):
        directory = Path(tmp) / "workloads" / "demo"
        directory.mkdir(parents=True)
        (directory / "workload.json").write_text(json.dumps({"cvms": [{"cvm": "usw9-aa", "domains": ["demo.example.com"]}]}))
        listing = Path(tmp) / "accepted-releases.json"
        listing.write_text(json.dumps({"schema": "accepted-releases/v2", "sequence": 7, "workloads": {
            "demo": {"models": ["demo/model"], "enforce": True, "releases": []}}}))
        subprocess.run(["git", "init", "-q", tmp], check=True)
        return listing

    def test_the_list_is_checked_before_it_is_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.clone(tmp)
            seen = []
            got = live.load_models(tmp, seen.append)
            self.assertEqual(seen, [path])
            self.assertEqual(got["demo"]["accepted"], [])
            self.assertEqual((got["demo"]["accepted_sequence"], got["demo"]["enforce"]), (7, True))

    def test_a_workload_the_list_does_not_name_has_nothing_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            listing = self.clone(tmp)
            listing.write_text(json.dumps({"schema": "accepted-releases/v2", "sequence": 1, "workloads": {}}))
            got = live.load_models(tmp, lambda path: None)
            self.assertEqual((got["demo"]["accepted"], got["demo"]["enforce"]), ([], False))

    def test_a_tag_the_list_names_must_exist(self):
        with tempfile.TemporaryDirectory() as tmp:
            listing = self.clone(tmp)
            listing.write_text(json.dumps({"schema": "accepted-releases/v2", "sequence": 1, "workloads": {"demo": {
                "models": [], "enforce": False, "releases": [{"release": "demo/2026-12-01", "compose_hashes": {}}]}}}))
            with self.assertRaises(live.LiveError):
                live.load_models(tmp, lambda path: None)

    def test_an_unsigned_list_stops_the_comparison(self):
        def refuse(path):
            raise live.LiveError(f"{path}: no valid signature")
        with tempfile.TemporaryDirectory() as tmp:
            self.clone(tmp)
            with self.assertRaises(live.LiveError):
                live.load_models(tmp, refuse)

    def test_the_signer_is_the_accepted_releases_workflow_on_main(self):
        self.assertTrue(live.ACCEPTED_SIGNER.endswith("/.github/workflows/accepted-releases.yml@refs/heads/main"))


if __name__ == "__main__":
    unittest.main()
