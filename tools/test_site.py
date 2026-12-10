"""Offline checks of site.py. Run: python3 -m unittest discover -s tools"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import site as _stdlib_site  # noqa: F401  (the standard library's `site` is already loaded under this name)
import importlib.util

SPEC = importlib.util.spec_from_file_location("visibility_site", Path(__file__).resolve().parent / "site.py")
site = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(site)

LIVE = {"observed_at": "2026-12-03T00:00:00Z", "gateway": "https://gateway.example.com",
        "counts": {"accepted": 1, "not-accepted": 0, "unknown": 0, "untracked": 1}, "no_session": ["demo/" + "2" * 40],
        "sessions": [{"endpoint": "demo.example.com", "model": "demo/<model>", "status": "accepted",
                      "release": "demo/2026-12-01", "compose_hash": "a" * 64},
                     {"endpoint": "other.example.com", "model": None, "status": "untracked", "release": None, "compose_hash": None}]}


class Rich(unittest.TestCase):
    def test_escapes_then_marks_code_and_links(self):
        got = site.rich("Run `a<b` then see https://example.com/x, or <script>.")
        self.assertEqual(got, 'Run <code>a&lt;b</code> then see <a href="https://example.com/x">https://example.com/x</a>, or &lt;script&gt;.')


def revision(name, files, subject="A change", event=None):
    return {"revision": name, "commit": name * 4, "at": "2026-12-01T10:00:00+00:00", "subject": subject,
            "event": event, "decision": None, "files": files}


class Build(unittest.TestCase):
    def build(self, tmp, **options):
        options.setdefault("revisions", [])
        return site.build(Path(tmp) / "out", **options), Path(tmp) / "out"

    def test_writes_the_page_and_the_files_for_programs(self):
        with tempfile.TemporaryDirectory() as tmp:
            live_path = Path(tmp) / "in.json"
            live_path.write_text(json.dumps(LIVE))
            names, out = self.build(tmp, live_path=live_path)
            self.assertEqual(names, ["claims.json", "favicon.ico", "index.html", "live.json", "llms.txt", "page.md", "repo", "repos.json",
                                     "revisions.json", "tasks"])
            page = (out / "index.html").read_text()
            claims = json.loads((out / "claims.json").read_text())
            for claim in claims["claims"]:
                self.assertIn(f'id="{claim["id"]}"', page)
            for subject in claims["subjects"]:
                self.assertIn(f'href="#contract-{subject}"', page)
                self.assertIn(f'<dialog id="contract-{subject}">', page)
            self.assertIn("other.example.com", page)
            self.assertLess(page.index('id="agent"'), page.index('id="running"'))
            self.assertLess(page.index('id="running"'), page.index('id="claims"'))
            self.assertLess(page.index('id="claims"'), page.index('id="changes"'))
            self.assertNotIn("<script src", page)
            self.assertIn('id="flow-request"', page)
            self.assertIn("Uncommitted changes", page)

    def test_a_build_without_live_data_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            names, out = self.build(tmp)
            self.assertNotIn("live.json", names)
            self.assertIn("No release data is included", (out / "index.html").read_text())

    def test_the_markdown_copy_holds_the_whole_specification(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, out = self.build(tmp)
            markdown = (out / "page.md").read_text()
            files = site.working_files()
            for name, text in files.items():
                if name.endswith("repos.json") or name.endswith(".md"):
                    self.assertIn(text.strip(), markdown, name)
            page = (out / "index.html").read_text()
            self.assertIn('data-copy="page-md"', page)
            self.assertIn(site.html.escape(markdown, quote=False), page)

    def test_every_repository_has_a_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, out = self.build(tmp)
            repos = json.loads((out / "repos.json").read_text())["repos"]
            for repo in repos:
                page = (out / "repo" / f"{site.repo_slug(repo['repository'])}.html").read_text()
                self.assertIn(site.html.escape(repo["repository"]), page)
            self.assertIn("gateway/measured-compose", (out / "repo" / "Dstack-TEE--private-ai-gateway.html").read_text())

    def test_repository_releases_show_on_the_index_and_the_repository_page(self):
        found = {"schema": "repo-releases/v1", "fetched_at": "2026-12-03T00:00:00Z", "inventory": self.inventory(), "repos": {"Phala-Network/sglang": [
            {"tag": "phala-v9", "commit": "c" * 40, "published_at": "2026-12-01T00:00:00Z", "url": "https://example.com/r"},
            {"tag": "phala-v8", "commit": None, "published_at": None, "url": "https://example.com/q"}]}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "repo-releases.json"
            path.write_text(json.dumps(found))
            names, out = self.build(tmp, repo_releases_path=path)
            self.assertIn("repo-releases.json", names)
            self.assertIn("phala-v9 · Dec 1, 2026", (out / "index.html").read_text())
            page = (out / "repo" / "Phala-Network--sglang.html").read_text()
            self.assertIn("phala-v8", page)
            self.assertIn("cccccccc", page)

    def inventory(self, extra=()):
        repos = json.loads((site.spec.SPEC / "repos.json").read_text())
        found = {name: [] for name in repos["organisations"]}
        for repo in repos["repos"]:
            if repo["source"] == "public":
                found[repo["repository"].split("/")[0]].append({"repository": repo["repository"], "description": "", "archived": False})
        for name, archived in extra:
            found[name.split("/")[0]].append({"repository": name, "description": "An <old> thing", "archived": archived})
        return found

    def test_every_other_public_repository_is_listed_as_outside_the_trusted_base(self):
        document = {"schema": "repo-releases/v1", "fetched_at": "2026-12-03T00:00:00Z", "repos": {},
                    "inventory": self.inventory([("Phala-Network/old-thing", True)])}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "repo-releases.json"
            path.write_text(json.dumps(document))
            _, out = self.build(tmp, repo_releases_path=path)
            page = (out / "index.html").read_text()
            self.assertIn('id="inventory"', page)
            self.assertIn("Phala-Network/old-thing", page)
            self.assertIn("An &lt;old&gt; thing", page)
            self.assertIn("1 other public repositories (1 archived)", page)
            self.assertIn("`old-thing` (archived)", (out / "page.md").read_text())

    def test_a_repository_of_the_service_must_be_public_in_its_organisation(self):
        document = {"schema": "repo-releases/v1", "fetched_at": "2026-12-03T00:00:00Z", "repos": {}, "inventory": self.inventory()}
        document["inventory"]["Phala-Network"] = [r for r in document["inventory"]["Phala-Network"] if r["repository"] != "Phala-Network/sglang"]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "repo-releases.json"
            path.write_text(json.dumps(document))
            with self.assertRaises(SystemExit) as raised:
                self.build(tmp, repo_releases_path=path)
            self.assertIn("Phala-Network/sglang", str(raised.exception))

    def test_nothing_that_is_a_link_holds_another_link(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, out = self.build(tmp)
            page = (out / "index.html").read_text()
            for row in site.re.findall(r'<a class="(?:row|repo|chip)".*?</a>', page, flags=site.re.S):
                self.assertEqual(row.count("<a "), 1, row[:120])

    def test_a_repository_is_found_by_its_full_or_its_distinctive_short_name(self):
        self.assertTrue(site.mentions("Phala-Network/pig-tail", "runs pig-tail beside it"))
        self.assertTrue(site.mentions("Dstack-TEE/dstack", "see Dstack-TEE/dstack."))
        self.assertFalse(site.mentions("Dstack-TEE/dstack", "a dstack CVM"))
        self.assertFalse(site.mentions("Phala-Network/kev", "Phala-Network/kev-other"))


ONE, TWO, THREE = "1" * 40, "2" * 40, "3" * 40
RELEASE = {"release": "demo/2026-12-01", "url": "https://example.com/r",
           "apps": [{"app_id": ONE, "compose_hash": "a" * 64}, {"app_id": TWO, "compose_hash": "b" * 64}],
           "source_commit": "c" * 40, "os": {"name": "dstack-9"}, "model_revisions": ["d" * 40], "images": [
               {"repository": "ghcr.io/us/engine", "tag": "v1", "digest": "sha256:" + "e" * 64,
                "provenance": {"repository": "Us/engine", "workflow": ".github/workflows/r.yml", "ref": "refs/tags/v1", "commit": "f" * 40}},
               {"repository": "docker.io/library/plain", "tag": "3", "digest": "sha256:" + "1" * 64, "provenance": None}]}
DOCUMENT = {"schema": "releases/v1", "source": "s", "workloads": {"demo": {
    "models": ["demo/<model>"], "accepted_sequence": 3, "enforce": False, "accepted": [RELEASE],
    "apps": [{"app_id": ONE, "kms": "base", "domains": ["demo.example.com"]},
             {"app_id": TWO, "kms": "base", "domains": ["two.example.com"]},
             {"app_id": THREE, "kms": "fast-eth", "domains": ["three.example.com"]}]}}}


class Chains(unittest.TestCase):
    def live(self):
        result = json.loads(json.dumps(LIVE))
        result["sessions"].append({"endpoint": "two.example.com", "model": "demo/<model>", "status": "unknown", "release": None,
                                   "compose_hash": "9" * 64})
        return result

    def test_each_app_gets_a_verdict_and_the_workload_one_from_its_serving_apps(self):
        (chain,) = site.chains(DOCUMENT, self.live())
        self.assertEqual({app["app_id"]: app["verdict"] for app in chain["apps"]}, {ONE: "match", TWO: "differs", THREE: "absent"})
        self.assertEqual({app["app_id"]: app["expected"] for app in chain["apps"]}, {ONE: "a" * 64, TWO: "b" * 64, THREE: None})
        self.assertEqual(chain["verdict"], "differs")
        self.assertEqual(site.chains(DOCUMENT, None)[0]["verdict"], "unobserved")
        only_good = json.loads(json.dumps(DOCUMENT))
        only_good["workloads"]["demo"]["apps"] = only_good["workloads"]["demo"]["apps"][:1]
        self.assertEqual(site.chains(only_good, self.live())[0]["verdict"], "match")

    def test_a_model_is_one_row_that_opens_into_its_evidence(self):
        page = site.page(site.working_files(), None, [], release_document=DOCUMENT, live_result=self.live())
        self.assertEqual(page.count('<details class="run"'), 1)
        self.assertNotIn('<details class="run" id="run-demo" open', page)  # a row opens only when asked to
        row = page[page.index('id="run-demo"'):page.index("</details>", page.index('id="run-demo"'))]
        self.assertIn("demo/&lt;model&gt;", row)
        self.assertIn("1 of 2 serving, 1 not serving", row)
        self.assertIn("does not run an accepted release", row)
        for value in ("9" * 12, "b" * 12, "two.example.com", "not serving", "1 of 2 also carry a verified build attestation"):
            self.assertIn(value, row)
        self.assertIn('data-copy="task-demo"', row)
        box = page[page.index('id="agent"'):page.index("</section>", page.index('id="agent"'))]
        self.assertEqual(box.count("<button"), 1)  # the whole page; a model's own check is in its row
        self.assertNotIn("{", site.re.sub(r"<[^>]+>", "", box))

    def test_many_models_stay_folded(self):
        many = json.loads(json.dumps(DOCUMENT))
        many["workloads"]["other"] = dict(many["workloads"]["demo"], apps=[{"app_id": ONE, "kms": "base", "domains": ["demo.example.com"]}])
        page = site.page(site.working_files(), None, [], release_document=many, live_result=self.live())
        self.assertEqual(page.count('<details class="run"'), 2)
        self.assertIn("1 of 2 serving workloads run an accepted release on every serving CVM.", page)

    def test_a_task_gives_an_agent_everything_it_needs_and_no_verdict_to_trust(self):
        (chain,) = site.chains(DOCUMENT, self.live())
        task = site.task_markdown(chain, "https://gateway.example.com")
        for needed in ("https://gateway.example.com/v1/aci/sessions", "two.example.com", "three.example.com", "accepted-releases.yml@refs/heads/main",
                       "release-publish.yml@refs/tags/TAG", "the compose hash of app `111111111111…` matches `demo/2026-12-01`", "tools/render.py hash demo", "nothing below is evidence"):
            self.assertIn(needed, task)

    def two_releases(self):
        """Release A (bare revisions) runs on the one app; release B (with weights) is accepted after it."""
        doc = json.loads(json.dumps(DOCUMENT))
        workload = doc["workloads"]["demo"]
        workload["apps"] = workload["apps"][:1]
        newer = json.loads(json.dumps(RELEASE))
        newer.update(release="demo/2026-12-02", url="https://example.com/releases/tag/demo/2026-12-02",
                     apps=[{"app_id": ONE, "compose_hash": "5" * 64}])
        del newer["model_revisions"]
        newer["weights"] = {"minilm": {"repository": "org/model", "revision": "6" * 40,
                                       "manifest": "weights.minilm.sha256", "manifest_sha256": "7" * 64}}
        workload["accepted"].append(newer)
        return doc

    def test_the_evidence_is_the_release_the_cvm_runs_not_the_newest_accepted(self):
        (chain,) = site.chains(self.two_releases(), LIVE)  # the app runs "a" * 64, release A's hash
        self.assertEqual(chain["release"]["release"], "demo/2026-12-02")
        self.assertEqual(self.shown(chain), [("demo/2026-12-01", [ONE])])
        self.assertEqual(chain["common"]["release"], "demo/2026-12-01")
        row = site.chain_html(chain, "https://gateway.example.com", "")
        self.assertIn("d" * 12, row)  # A's revision
        self.assertNotIn("7" * 12, row)  # not B's manifest
        task = site.task_markdown(chain, "https://gateway.example.com")
        self.assertIn("the compose hash of every app matches `demo/2026-12-01`", task)
        self.assertIn("bare `model_revisions`", task)
        self.assertNotIn("manifest_sha256", task)

    def test_a_release_with_weights_shows_its_manifests_and_the_task_rebuilds_them(self):
        doc = self.two_releases()
        live = json.loads(json.dumps(LIVE))
        live["sessions"][0]["compose_hash"] = "5" * 64
        (chain,) = site.chains(doc, live)
        self.assertEqual(self.shown(chain), [("demo/2026-12-02", [ONE])])
        row = site.chain_html(chain, "https://gateway.example.com", "")
        self.assertIn("checked file by file", row)
        self.assertIn("org/model", row)
        self.assertIn("https://example.com/releases/download/demo/2026-12-02/weights.minilm.sha256", row)
        task = site.task_markdown(chain, "https://gateway.example.com")
        self.assertIn("manifest_sha256", task)
        self.assertIn("https://huggingface.co/REPOSITORY/resolve/REVISION/PATH", task)

    def test_with_no_cvm_seen_the_evidence_is_the_latest_release_as_declared(self):
        (chain,) = site.chains(self.two_releases(), {"sessions": [], "observed_at": "t", "gateway": "g"})
        self.assertEqual(self.shown(chain), [("demo/2026-12-02", [])])
        self.assertIsNone(chain["common"])
        self.assertEqual(chain["verdict"], "absent")
        row = site.chain_html(chain, "https://gateway.example.com", "")
        self.assertIn("No app of this workload is serving.", row)
        self.assertIn('<span class="status absent">not serving</span>', row)
        self.assertIn('<li class="idle">', row)
        self.assertNotIn("Until that CVM is redeployed", row)
        self.assertIn("no app was serving, so the gateway reported no hash", site.task_markdown(chain, "https://gateway.example.com"))
        (unobserved,) = site.chains(self.two_releases(), None)
        self.assertIn("Which release the CVMs run is unknown", site.chain_html(unobserved, "g", ""))

    @staticmethod
    def shown(chain):
        return [(item["release"]["release"], item["apps"]) for item in chain["shown"]]

    def session(self, endpoint, digest):
        return {"endpoint": endpoint, "model": "demo/<model>", "status": "accepted", "release": None, "compose_hash": digest}

    def test_one_app_running_two_accepted_releases_shows_both_whatever_the_order(self):
        doc = self.two_releases()  # A gives app ONE "a" * 64, B gives it "5" * 64
        views = []
        for order in (("a", "5"), ("5", "a")):
            live = {"observed_at": "t", "gateway": "g", "sessions": [self.session("demo.example.com", c * 64) for c in order]}
            (chain,) = site.chains(doc, live)
            views.append((self.shown(chain), chain["common"], chain["apps"][0]["releases"], site.chain_html(chain, "g", ""),
                          site.task_markdown(chain, "g")))
        self.assertEqual(views[0], views[1])
        shown, common, releases, row, task = views[0]
        self.assertEqual((shown, common), ([("demo/2026-12-02", [ONE]), ("demo/2026-12-01", [ONE])], None))
        self.assertEqual(releases, ["demo/2026-12-01", "demo/2026-12-02"])
        self.assertIn("7" * 12, row)  # B's manifest
        self.assertIn("d" * 12, row)  # and A's revision
        self.assertIn("only for the apps listed with it", row)
        self.assertIn("manifest_sha256", task)
        self.assertIn("9. A release that lists bare `model_revisions`", task)

    def test_two_apps_on_two_accepted_releases_both_match_and_neither_speaks_for_the_other(self):
        doc = self.two_releases()
        workload = doc["workloads"]["demo"]
        workload["apps"].append({"app_id": TWO, "kms": "base", "domains": ["two.example.com"]})
        workload["accepted"][1]["apps"].append({"app_id": TWO, "compose_hash": "8" * 64})
        live = {"observed_at": "t", "gateway": "g", "sessions": [self.session("demo.example.com", "a" * 64),
                                                                  self.session("two.example.com", "8" * 64)]}
        (chain,) = site.chains(doc, live)
        self.assertEqual(chain["verdict"], "match")
        self.assertIsNone(chain["common"])
        self.assertEqual(self.shown(chain), [("demo/2026-12-02", [TWO]), ("demo/2026-12-01", [ONE])])
        task = site.task_markdown(chain, "g")
        self.assertNotIn("unknown", task)
        self.assertIn("the compose hash of app `222222222222…` matches `demo/2026-12-02`; "
                      "the compose hash of app `111111111111…` matches `demo/2026-12-01`", task)
        self.assertIn("Release demo/2026-12-02 is signed", site.chain_html(chain, "g", ""))

    def test_an_app_that_is_not_serving_does_not_lower_the_ones_that_serve_nor_take_their_release(self):
        doc = json.loads(json.dumps(DOCUMENT))
        doc["workloads"]["demo"]["apps"] = doc["workloads"]["demo"]["apps"][:2]
        (chain,) = site.chains(doc, LIVE)  # ONE runs A; TWO has no session
        self.assertEqual(chain["verdict"], "match")
        self.assertEqual({app["app_id"]: app["verdict"] for app in chain["apps"]}, {ONE: "match", TWO: "absent"})
        self.assertIsNone(chain["common"])  # the release is ONE's; nothing is said of what TWO holds
        self.assertEqual(self.shown(chain), [("demo/2026-12-01", [ONE])])
        self.assertIn("no accepted release matched app `222222222222…`", site.task_markdown(chain, "g"))
        row = site.chain_html(chain, "g", "")
        self.assertIn("matches this release", row)
        self.assertIn("1 of 1 serving, 1 not serving", row)
        self.assertIn('<span class="status accepted">runs an accepted release</span>', row)
        self.assertIn('<li class="ok">', row)
        self.assertIn("the gateway forwards nothing to it", row)

    def test_a_workload_with_no_serving_app_says_which_workload_serves_its_models(self):
        doc = json.loads(json.dumps(DOCUMENT))
        idle = doc["workloads"]["demo"]
        idle["apps"] = [{"app_id": THREE, "kms": "fast-eth", "domains": ["three.example.com"]}]
        doc["workloads"]["cohost"] = dict(json.loads(json.dumps(DOCUMENT["workloads"]["demo"])),
                                          models=["demo/<model>", "other/model"],
                                          apps=[{"app_id": ONE, "kms": "base", "domains": ["demo.example.com"]}])
        chains = {chain["workload"]: chain for chain in site.chains(doc, LIVE)}
        self.assertEqual((chains["demo"]["verdict"], chains["cohost"]["verdict"]), ("absent", "match"))
        self.assertEqual(chains["demo"]["served_by"], {"demo/<model>": ["cohost"]})
        self.assertEqual(chains["cohost"]["served_by"], {})
        self.assertIn("Served now: <code>demo/&lt;model&gt;</code> by workload <code>cohost</code>.", site.chain_html(chains["demo"], "g", ""))
        page = site.page(site.working_files(), None, [], release_document=doc, live_result=LIVE)
        self.assertIn("1 of 1 serving workloads run an accepted release on every serving CVM; 1 is not serving.", page)

    def test_times_come_from_the_observation_and_the_signature_log(self):
        self.assertEqual(site.signed_time([{"verificationResult": {"verifiedTimestamps": [
            {"type": "Tlog", "timestamp": "2026-12-09T09:34:39+08:00"}]}}]), "2026-12-09T01:34:39Z")
        self.assertIsNone(site.signed_time([{"verificationResult": {}}]))
        doc = self.two_releases()
        doc["workloads"]["demo"]["accepted"][0]["signed_at"] = "2026-12-01T10:00:00Z"
        (chain,) = site.chains(doc, LIVE)  # the app runs release A
        row = site.chain_html(chain, "g", "")
        self.assertIn('<span class="ago" data-at="2026-12-01T10:00:00Z"></span></span></summary>', row)
        self.assertIn("Signed 2026-12-01 10:00 UTC", row)
        self.assertIn("When this was written (the gateway was read at 2026-12-03T00:00:00Z):", site.task_markdown(chain, "g"))
        page = site.page(site.working_files(), None, [], release_document=doc, live_result=LIVE)
        self.assertIn('data-at="2026-12-03T00:00:00Z" data-stale="7200"></span><time datetime="2026-12-03T00:00:00Z">2026-12-03 00:00 UTC</time>', page)
        self.assertIn('<link rel="icon" href="favicon.ico">', page)
        # No signing time recorded, no observation: nothing is invented.
        (bare,) = site.chains(self.two_releases(), None)
        self.assertNotIn('class="ago"', site.chain_html(bare, "g", ""))
        self.assertIn("When this was written:\n", site.task_markdown(bare, "g"))

    def test_releases_carry_weights_or_the_revisions_of_releases_from_before(self):
        models = Path(tempfile.mkdtemp())
        (models / "workloads" / "demo").mkdir(parents=True)
        (models / "workloads" / "demo" / "workload.json").write_text(json.dumps(
            {"models": ["demo/m"], "apps": [{"app_id": ONE, "kms": "base", "domains": ["demo.example.com"]}]}))
        loaded = {"demo": {"accepted": ["demo/a", "demo/b"], "accepted_sequence": 1, "enforce": False,
                           "releases": {"demo/a": {ONE: "a" * 64}, "demo/b": {ONE: "b" * 64}}}}
        base = {"source_commit": "c" * 40, "os": {"name": "x"}, "images": []}
        measured = {"demo/a": dict(base, model_revisions=["d" * 40]),
                    "demo/b": dict(base, weights={"w": {"repository": "r"}}, signed_at="2026-12-02T00:00:00Z")}
        original = site.live.load_models
        site.live.load_models = lambda _: loaded
        try:
            document = site.releases(models, measurements=measured.get)
        finally:
            site.live.load_models = original
        a, b = document["workloads"]["demo"]["accepted"]
        self.assertEqual((a.get("model_revisions"), "weights" in a), (["d" * 40], False))
        self.assertEqual((b.get("weights"), "model_revisions" in b), ({"w": {"repository": "r"}}, False))
        self.assertEqual((a.get("signed_at"), b.get("signed_at")), (None, "2026-12-02T00:00:00Z"))

    def test_multi_domain_app_checks_all_domains_and_lists_them_in_task(self):
        doc = json.loads(json.dumps(DOCUMENT))
        doc["workloads"]["demo"]["apps"] = [{"app_id": ONE, "kms": "phala", "domains": ["demo.example.com", "alt.example.com"]}]
        live = json.loads(json.dumps(LIVE))
        live["sessions"].append({"endpoint": "alt.example.com", "model": "demo/alt", "status": "unknown", "release": None, "compose_hash": "9" * 64})
        (chain,) = site.chains(doc, live)
        self.assertEqual(chain["verdict"], "differs")
        self.assertEqual([item["compose_hash"] for item in chain["apps"][0]["running"]], ["a" * 64, "9" * 64])
        self.assertIn("alt.example.com", site.task_markdown(chain, "https://gateway.example.com"))

    def test_the_markdown_copy_puts_the_state_and_the_checks_before_the_specification(self):
        markdown = site.page_markdown(site.working_files(), None, DOCUMENT, self.live())
        self.assertLess(markdown.index("## Live comparison"), markdown.index("## Checks, one per tracked workload"))
        self.assertLess(markdown.index("### Check `demo`"), markdown.index("*The specification begins here.*"))

    def test_the_claims_step_is_three_numbers_and_one_row_per_subject(self):
        page = site.page(site.working_files(), None, [])
        claims = json.loads(site.working_files()["claims.json"])
        step = page[page.index('id="claims"'):page.index('id="changes"')]
        self.assertEqual(step.count('class="col '), 3)
        self.assertEqual(step.count('class="row"'), len(claims["subjects"]))
        self.assertNotIn(claims["claims"][0]["claim"], step)  # the statements are one click away, not all on the page

    def test_the_key_swatches_share_no_class_with_other_parts_of_the_page(self):
        page = site.page(site.working_files(), None, [])
        swatches = site.re.findall(r'<i class="([^"]+)"></i>', page)
        self.assertEqual(len(swatches), len(site.KEY))
        for classes in swatches:
            for name in classes.split():
                self.assertTrue(name == "sw" or name.startswith("sw-"), name)

    def test_sections_carry_no_numbers_and_the_data_files_are_one_line_in_the_footer(self):
        page = site.page(site.working_files(), None, [])
        self.assertNotIn('class="n">1<', page)
        self.assertNotIn("Files for programs", page)
        footer = page[page.index("<footer>"):page.index("</footer>")]
        self.assertIn('href="llms.txt"', footer)

    def test_no_id_is_used_twice(self):
        page = site.page(site.working_files(), None, [], release_document=DOCUMENT, live_result=self.live())
        ids = site.re.findall(r' id="([^"]+)"', page)
        self.assertEqual(sorted(set(ids)), sorted(ids))

    def test_no_python_value_leaks_into_the_page(self):
        page = site.page(site.working_files(), None, [], release_document=DOCUMENT, live_result=self.live())
        visible = site.re.sub(r"<(script|style)\b.*?</\1>", "", page, flags=site.re.S)
        visible = site.re.sub(r"<[^>]+>", " ", visible)
        for leak in ("{'", "': '", "None", "True,", "[{"):
            self.assertNotIn(leak, visible, leak)

class Revisions(unittest.TestCase):
    def test_each_past_revision_is_a_page_and_the_latest_is_the_site_root(self):
        files = site.working_files()
        older = dict(files, **{"concepts.md": "# Concepts\n\nAn earlier wording.\n"})
        older.pop("flows.json")
        history = [revision("aaaaaaaaaaaa", files, "Newest", event="release demo/2026-12-01"), revision("bbbbbbbbbbbb", older, "Older")]
        with tempfile.TemporaryDirectory() as tmp:
            site.build(tmp, revisions=history)
            out = Path(tmp)
            latest = (out / "index.html").read_text()
            self.assertIn("Revision aaaaaaaaaaaa · Dec 1, 2026", latest)
            self.assertIn("release demo/2026-12-01", latest)
            self.assertIn('href="r/bbbbbbbbbbbb/"', latest)
            self.assertFalse((out / "r" / "aaaaaaaaaaaa").exists())
            past = (out / "r" / "bbbbbbbbbbbb" / "index.html").read_text()
            self.assertIn("An earlier wording.", past)
            self.assertIn("You are reading a past revision", past)
            self.assertNotIn('id="running"', past)
            self.assertIn("Past revision bbbbbbbbbbbb", past)
            self.assertIn("An earlier wording.", (out / "r" / "bbbbbbbbbbbb" / "page.md").read_text())
            listed = json.loads((out / "revisions.json").read_text())["revisions"]
            self.assertEqual([entry["page"] for entry in listed], ["page.md", "r/bbbbbbbbbbbb/page.md"])

    def test_a_changed_working_tree_is_not_passed_off_as_the_latest_revision(self):
        files = site.working_files()
        history = [revision("aaaaaaaaaaaa", dict(files, **{"data.md": "# Data\n\nOld.\n"}))]
        with tempfile.TemporaryDirectory() as tmp:
            site.build(tmp, revisions=history)
            self.assertIn("Uncommitted changes", (Path(tmp) / "index.html").read_text())
            self.assertTrue((Path(tmp) / "r" / "aaaaaaaaaaaa" / "index.html").exists())

    def test_history_reads_the_commits_that_changed_the_specification(self):
        got = site.history()
        self.assertTrue(got)
        self.assertRegex(got[0]["revision"], r"^[0-9a-f]{12}$")
        self.assertIn("claims.json", got[-1]["files"])
        root = site.subprocess.run(["git", "-C", str(site.ROOT), "rev-list", "--max-parents=0", "HEAD"],
                                   check=True, capture_output=True, text=True).stdout.split()
        self.assertIn(got[-1]["commit"], root)

    def test_a_revision_is_described_by_what_it_changed(self):
        files = site.working_files()
        claims = json.loads(files["claims.json"])
        older_claims = json.loads(files["claims.json"])
        older_claims["claims"] = older_claims["claims"][1:]
        older_claims["claims"][0] = dict(older_claims["claims"][0], claim="An earlier wording.")
        repos = json.loads(files["repos.json"])
        repos["repos"] = repos["repos"][1:]
        older = dict(files, **{"claims.json": json.dumps(older_claims), "repos.json": json.dumps(repos), "data.md": "# Data\n\nOld.\n"})
        got = " ".join(site.revision_summary(files, older))
        self.assertIn(f"Claims added: {claims['claims'][0]['id']}.", got)
        self.assertIn(f"Claims reworded: {claims['claims'][1]['id']}.", got)
        self.assertIn("Repositories added: Dstack-TEE/private-ai-gateway.", got)
        self.assertIn("Background text changed: data.", got)
        self.assertIn("First revision", site.revision_summary(files, None)[0])
        self.assertIn("no claim", site.revision_summary(files, dict(files, **{"claims.json": files["claims.json"] + " "}))[0])


class Flows(unittest.TestCase):
    def test_the_flows_are_well_formed_and_every_step_is_drawn(self):
        document = json.loads((site.spec.SPEC / "flows.json").read_text())
        self.assertEqual(site.flow.problems(document), [])
        for one in document["flows"]:
            drawn = site.flow.svg(one)
            self.assertEqual(drawn.count('class="badge"'), len(one["edges"]))
            for node in one["nodes"]:
                self.assertIn(site.html.escape(node["title"]), drawn)

    def test_a_step_without_an_edge_and_an_edge_without_a_step_are_problems(self):
        document = json.loads((site.spec.SPEC / "flows.json").read_text())
        document["flows"][0]["steps"].append("An extra step.")
        document["flows"][1]["edges"][0]["n"] = 99
        found = site.flow.problems(document)
        self.assertTrue(any("step 7 has no edge" in problem for problem in found))
        self.assertTrue(any("has no step" in problem for problem in found))

    def test_every_repository_a_flow_names_is_in_repos_json(self):
        known = {repo["repository"] for repo in json.loads((site.spec.SPEC / "repos.json").read_text())["repos"]}
        for one in json.loads((site.spec.SPEC / "flows.json").read_text())["flows"]:
            self.assertLessEqual(set(site.flow_repos(one)), known)


class Markdown(unittest.TestCase):
    def test_blocks(self):
        got = site.md.to_html("# T\n\nA `c<d` and *e* and **f**.\n\n- one\n  more\n- two\n\n1. x\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n\n```sh\nx < y\n```\n<!-- gone -->", shift=1)
        self.assertIn('<h2 id="t">T</h2>', got)
        self.assertIn("<p>A <code>c&lt;d</code> and <em>e</em> and <strong>f</strong>.</p>", got)
        self.assertIn("<ul><li>one more</li><li>two</li></ul>", got)
        self.assertIn("<ol><li>x</li></ol>", got)
        self.assertIn("<td>1</td><td>2</td>", got)
        self.assertIn("<pre><code>x &lt; y</code></pre>", got)
        self.assertNotIn("gone", got)

    def test_links_between_specification_files_point_into_the_page(self):
        got = site.md.inline("[a](contracts/boundary.md) [b](data.md) [c](https://example.com/x)", site.spec_link)
        self.assertEqual(got, '<a href="#contract-boundary">a</a> <a href="#doc-data">b</a> <a href="https://example.com/x">c</a>')


if __name__ == "__main__":
    unittest.main()
