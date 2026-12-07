"""Offline checks of repo_releases.py. Run: python3 -m unittest discover -s tools"""
import datetime
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import repo_releases


def api(answers):
    return lambda path: answers[path.split("?")[0]]


class Releases(unittest.TestCase):
    def test_published_releases_with_the_commit_of_their_tag(self):
        got = repo_releases.releases("o/r", api({
            "repos/o/r/tags": [{"name": "v2", "commit": {"sha": "b" * 40}}, {"name": "v1", "commit": {"sha": "a" * 40}}],
            "repos/o/r/releases": [
                {"tag_name": "v3", "draft": True, "published_at": None, "html_url": "u3"},
                {"tag_name": "v2", "draft": False, "published_at": "2026-12-02T00:00:00Z", "html_url": "u2"}]}))
        self.assertEqual(got, [{"tag": "v2", "commit": "b" * 40, "published_at": "2026-12-02T00:00:00Z", "url": "u2"}])

    def test_a_repository_without_releases_lists_its_tags(self):
        got = repo_releases.releases("o/r", api({
            "repos/o/r/tags": [{"name": "0.3.0", "commit": {"sha": "a" * 40}}], "repos/o/r/releases": []}))
        self.assertEqual(got, [{"tag": "0.3.0", "commit": "a" * 40, "published_at": None, "url": "https://github.com/o/r/tree/0.3.0"}])

    def test_only_public_repositories_are_read_and_the_organisations_are_listed_in_full(self):
        repos = {"organisations": ["o"],
                 "repos": [{"repository": "o/r", "source": "public"}, {"repository": "control plane", "source": "closed"}]}
        got = repo_releases.collect(repos, api({"repos/o/r/tags": [], "repos/o/r/releases": [], "orgs/o/repos": [
            {"full_name": "o/z", "description": None, "archived": True}, {"full_name": "o/r", "description": "d", "archived": False}]}),
            datetime.datetime(2026, 12, 3, tzinfo=datetime.timezone.utc))
        self.assertEqual(got, {"schema": "repo-releases/v1", "fetched_at": "2026-12-03T00:00:00Z", "repos": {"o/r": []},
                               "inventory": {"o": [{"repository": "o/r", "description": "d", "archived": False},
                                                   {"repository": "o/z", "description": "", "archived": True}]}})


if __name__ == "__main__":
    unittest.main()
