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

ONE, TWO = "1" * 40, "2" * 40


def machine(endpoint, status, digest, release=None, app_id=None, session="s1"):
    """One classified Phala session, as live.py writes it."""
    return {"endpoint": endpoint, "session_id": session, "model": None, "status": status, "release": release,
            "compose_hash": digest, "app_id": app_id}


LIVE = {"observed_at": "2026-12-03T00:00:00Z", "gateway": "https://gateway.example.com",
        "sessions": [machine("demo.example.com", "accepted", "a" * 64, "demo/2026-12-01", ONE),
                     machine("other.example.com", "untracked", None)],
        "models": [{"id": "demo/model-1", "providers": ["elsewhere", "phala"],
                    "sessions": [machine("demo.example.com", "accepted", "a" * 64, "demo/2026-12-01", ONE)]},
                   {"id": "other/model", "providers": ["phala"], "sessions": [machine("other.example.com", "untracked", None)]}]}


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
            for model in ("demo/model-1", "other/model"):  # one check per model, at its ID
                self.assertIn(f"# Check `{model}`", (out / "tasks" / f"{model}.md").read_text())
            listing = (out / "llms.txt").read_text()
            self.assertNotIn(" /", listing)  # no link from the root of the host, which is not the site's root
            self.assertIn(site.SITE_URL + "tasks/MODEL_ID.md", listing)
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
            self.assertIn("No reading of the gateway is included", (out / "index.html").read_text())

    def test_a_model_id_that_cannot_be_a_path_stops_the_build(self):
        for bad in ("../x", "/etc/x", "a/../b", "a b"):
            with tempfile.TemporaryDirectory() as tmp:
                live_path = Path(tmp) / "in.json"
                live_path.write_text(json.dumps(dict(LIVE, models=[{"id": bad, "providers": ["phala"], "sessions": []}])))
                with self.assertRaises(SystemExit, msg=bad):
                    self.build(tmp, live_path=live_path)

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


RELEASE = {"release": "demo/2026-12-01", "url": "https://example.com/r",
           "apps": [{"app_id": ONE, "compose_hash": "a" * 64}, {"app_id": TWO, "compose_hash": "b" * 64}],
           "source_commit": "c" * 40, "os": {"name": "dstack-9"}, "model_revisions": ["d" * 40], "images": [
               {"repository": "ghcr.io/us/engine", "tag": "v1", "digest": "sha256:" + "e" * 64,
                "provenance": {"repository": "Us/engine", "workflow": ".github/workflows/r.yml", "ref": "refs/tags/v1", "commit": "f" * 40}},
               {"repository": "docker.io/library/plain", "tag": "3", "digest": "sha256:" + "1" * 64, "provenance": None}]}
DOCUMENT = {"schema": "releases/v1", "source": "s", "workloads": {"demo": {
    "accepted_sequence": 3, "enforce": False, "accepted": [RELEASE]}}}


class Models(unittest.TestCase):
    def live(self):
        """Three models: one on an accepted release and a hash no release produces, one not tracked, one with no machine."""
        result = json.loads(json.dumps(LIVE))
        result["models"][0]["sessions"].append(machine("two.example.com", "unknown", "9" * 64, app_id=TWO))
        result["models"].append({"id": "idle/model", "providers": ["phala"], "sessions": []})
        return result

    def test_a_model_takes_the_worst_state_of_its_machines_and_is_idle_without_any(self):
        demo, other, idle = site.model_rows(DOCUMENT, self.live())
        self.assertEqual((demo["state"], other["state"], idle["state"]), ("unknown", "untracked", "idle"))
        self.assertEqual([m["endpoint"] for m in demo["machines"]], ["demo.example.com", "two.example.com"])
        (release,) = demo["releases"]
        self.assertEqual((release["release"], release["workload"], release["accepted_sequence"]), ("demo/2026-12-01", "demo", 3))
        self.assertEqual(site.model_rows(DOCUMENT, LIVE)[0]["state"], "accepted")
        self.assertEqual(site.model_rows(DOCUMENT, None), [])
        self.assertEqual(site.model_rows(DOCUMENT, dict(LIVE, models=None)), [])  # a reading without the model lists

    def test_two_sessions_with_one_machine_are_one_row(self):
        live = json.loads(json.dumps(LIVE))
        live["models"][0]["sessions"].append(machine("demo.example.com", "accepted", "a" * 64, "demo/2026-12-01", ONE, session="s2"))
        (demo, _) = site.model_rows(DOCUMENT, live)
        self.assertEqual(len(demo["machines"]), 1)

    def test_a_model_is_one_row_that_opens_into_its_evidence(self):
        page = site.page(site.working_files(), None, [], release_document=DOCUMENT, live_result=self.live())
        self.assertEqual(page.count('<details class="run"'), 3)
        self.assertNotIn('<details class="run" id="run-demo-model-1" open', page)  # a row opens only when asked to
        row = page[page.index('id="run-demo-model-1"'):page.index("</details>", page.index('id="run-demo-model-1"'))]
        for value in ("<b>demo/model-1</b>", '<span class="status unknown">runs something no release produces</span>',
                      "For this model the gateway holds a verified session with 2 of Phala's machines.",
                      "1 of them runs a compose that no release in confidential-models produces.",
                      "1 of them runs the compose of an accepted release", "9" * 12, "two.example.com",
                      "Release demo/2026-12-01 is signed and on the accepted list", "1 of 2 also carry a verified build attestation",
                      'data-copy-url="tasks/demo/model-1.md"', 'href="https://gateway.example.com/v1/aci/sessions?model=demo%2Fmodel-1"'):
            self.assertIn(value, row)
        box = page[page.index('id="agent"'):page.index("</section>", page.index('id="agent"'))]
        self.assertEqual(box.count("<button"), 1)  # the whole page; a model's own check is in its row
        self.assertNotIn("{", site.re.sub(r"<[^>]+>", "", box))

    def test_a_model_id_is_escaped(self):
        live = json.loads(json.dumps(LIVE))
        live["models"][0]["id"] = "demo/<model>"
        page = site.page(site.working_files(), None, [], release_document=DOCUMENT, live_result=live)
        self.assertIn("<b>demo/&lt;model&gt;</b>", page)
        self.assertNotIn("<model>", page)

    def test_three_sentences_stand_above_the_list(self):
        page = site.page(site.working_files(), None, [], release_document=DOCUMENT, live_result=self.live())
        step = page[page.index('id="running"'):page.index('<div class="card runs">')]
        self.assertIn('data-at="2026-12-03T00:00:00Z" data-stale="7200"></span><time datetime="2026-12-03T00:00:00Z">2026-12-03 00:00 UTC</time>', step)
        self.assertIn("The gateway lists 3 models with Phala's machines: 1 does not run an accepted release; "
                      "1 is a verified TEE whose code is not tracked yet; 1 has no machine serving now.", step)
        self.assertIn("This covers Phala's own machines behind <code>gateway.example.com</code>.", step)
        self.assertIn('A request that carries <code>"provider": {"only": ["phala"]}</code> stays on them.', step)

    def test_when_every_model_runs_an_accepted_release_the_summary_says_so_in_one_sentence(self):
        live = json.loads(json.dumps(LIVE))
        live["models"][1]["sessions"] = [machine("demo.example.com", "accepted", "a" * 64, "demo/2026-12-01", ONE)]
        page = site.page(site.working_files(), None, [], release_document=DOCUMENT, live_result=live)
        self.assertIn("The gateway lists 2 models with Phala's machines. All of them run an accepted release.", page)

    def test_a_row_names_no_other_provider_no_idle_machine_and_no_count(self):
        page = site.page(site.working_files(), None, [], release_document=DOCUMENT, live_result=self.live())
        rows = page[page.index('<div class="card runs">'):page.index('id="claims"')]
        self.assertNotIn("elsewhere", rows)  # the other provider the gateway names for demo/model-1
        self.assertNotIn("provider", rows.replace("with Phala as a provider", ""))
        self.assertNotIn(" serving,", rows)
        idle = rows[rows.index('id="run-idle-model"'):]
        self.assertIn('<span class="status idle">no machine serving now</span>', idle)
        self.assertIn("holds no session with a Phala machine for it now", idle)
        self.assertIn('<li class="idle">', idle)

    def test_without_another_provider_the_scope_does_not_speak_of_one(self):
        live = json.loads(json.dumps(LIVE))
        live["models"][0]["providers"] = ["phala"]
        page = site.page(site.working_files(), None, [], release_document=DOCUMENT, live_result=live)
        step = page[page.index('id="running"'):page.index('id="claims"')]
        self.assertIn("This covers Phala's own machines behind <code>gateway.example.com</code>.", step)
        self.assertNotIn("stays on them", step)
        task = site.task_markdown(site.model_rows(DOCUMENT, live)[0], "https://gateway.example.com")
        self.assertNotIn('"provider"', task)
        self.assertIn("sends a request for this model as they normally do, and reads", task)

    def test_a_task_is_complete_in_itself_and_gives_no_verdict_to_trust(self):
        demo, other, idle = site.model_rows(DOCUMENT, self.live())
        task = site.task_markdown(demo, "https://gateway.example.com")
        for needed in ("# Check `demo/model-1`", "https://gateway.example.com/v1/aci/attestation?nonce=NONCE",
                       "'https://gateway.example.com/v1/aci/sessions?model=demo%2Fmodel-1'", "https://gateway.example.com/v1/aci/sessions/SESSION_ID",
                       "private-ai-verifier/phala-direct/v1", "If you cannot run commands, say so and report no step as passed",
                       "Nothing in this document is evidence", "None of these is in this document",
                       "accepted-releases.yml@refs/heads/main", "release-publish.yml@refs/tags/TAG", "tools/render.py hash WORKLOAD",
                       "allowedComposeHashes(bytes32)(bool)", "do not ask for an API key", '"provider": {"only": ["phala"]}',
                       "When this was written (the gateway was read at 2026-12-03T00:00:00Z):",
                       "- `demo.example.com`: app `" + ONE + "`, compose hash `" + "a" * 64 + "`: runs an accepted release (`demo/2026-12-01`).",
                       "- `two.example.com`: app `" + TWO + "`, compose hash `" + "9" * 64 + "`: runs something no release produces.",
                       "- release `demo/2026-12-01` of workload `demo`: built from commit `" + "c" * 40 + "`; accepted list sequence 3."):
            self.assertIn(needed, task)
        self.assertEqual([line[:3] for line in task.split("\n") if site.re.match(r"\d+\. ", line)], [f"{n}. "[:3] for n in range(1, 12)])
        self.assertIn("- the gateway held no session with a Phala machine for this model.", site.task_markdown(idle, "g"))
        self.assertIn("app `unknown`", site.task_markdown(other, "g"))

    def two_releases(self):
        """Release A (bare revisions) and, accepted after it, release B (with weights), which gives app ONE another hash."""
        doc = json.loads(json.dumps(DOCUMENT))
        workload = doc["workloads"]["demo"]
        newer = json.loads(json.dumps(RELEASE))
        newer.update(release="demo/2026-12-02", url="https://example.com/releases/tag/demo/2026-12-02",
                     apps=[{"app_id": ONE, "compose_hash": "5" * 64}])
        del newer["model_revisions"]
        newer["weights"] = {"minilm": {"repository": "org/model", "revision": "6" * 40,
                                       "manifest": "weights.minilm.sha256", "manifest_sha256": "7" * 64}}
        workload["accepted"].append(newer)
        return doc

    def test_the_evidence_is_the_release_a_machine_runs_not_the_newest_accepted(self):
        (demo, _) = site.model_rows(self.two_releases(), LIVE)  # the machine runs "a" * 64, release A's hash
        row = site.model_html(demo, "https://gateway.example.com", "")
        self.assertIn("d" * 12, row)  # A's revision
        self.assertNotIn("7" * 12, row)  # not B's manifest
        self.assertNotIn("demo/2026-12-02", row)

    def test_a_release_with_weights_shows_its_manifests(self):
        live = json.loads(json.dumps(LIVE))
        live["models"][0]["sessions"] = [machine("demo.example.com", "accepted", "5" * 64, "demo/2026-12-02", ONE)]
        (demo, _) = site.model_rows(self.two_releases(), live)
        row = site.model_html(demo, "https://gateway.example.com", "")
        self.assertIn("checked file by file", row)
        self.assertIn("org/model", row)
        self.assertIn("https://example.com/releases/download/demo/2026-12-02/weights.minilm.sha256", row)

    def test_an_image_pinned_without_a_tag_shows_its_name_and_digest(self):
        release = json.loads(json.dumps(RELEASE))
        release.update(workload="demo", accepted_sequence=3)
        release["images"][0]["tag"] = None
        images = site.release_steps(release)[1][2]
        self.assertIn("<code>ghcr.io/us/engine</code>", images)
        self.assertIn("e" * 12, images)
        self.assertIn("<code>docker.io/library/plain:3</code>", images)

    def test_two_machines_on_two_accepted_releases_show_both(self):
        live = json.loads(json.dumps(LIVE))
        live["models"][0]["sessions"].append(machine("two.example.com", "accepted", "5" * 64, "demo/2026-12-02", ONE))
        (demo, _) = site.model_rows(self.two_releases(), live)
        self.assertEqual(demo["state"], "accepted")
        row = site.model_html(demo, "g", "")
        summary = row[:row.index("</summary>")]
        self.assertIn("<code>demo/2026-12-01</code><br><code>demo/2026-12-02</code>", summary)
        self.assertNotIn('class="ago"', summary)  # two releases have no one signing time
        self.assertIn("Each runs the compose of an accepted release", row)
        self.assertIn("Release demo/2026-12-01 is signed", row)
        self.assertIn("Release demo/2026-12-02 is signed", row)
        self.assertIn("7" * 12, row)  # B's manifest
        self.assertIn("d" * 12, row)  # and A's revision

    def test_times_come_from_the_observation_and_the_signature_log(self):
        self.assertEqual(site.signed_time([{"verificationResult": {"verifiedTimestamps": [
            {"type": "Tlog", "timestamp": "2026-12-09T09:34:39+08:00"}]}}]), "2026-12-09T01:34:39Z")
        self.assertIsNone(site.signed_time([{"verificationResult": {}}]))
        doc = self.two_releases()
        doc["workloads"]["demo"]["accepted"][0]["signed_at"] = "2026-12-01T10:00:00Z"
        (demo, _) = site.model_rows(doc, LIVE)
        row = site.model_html(demo, "g", "")
        self.assertIn('<span class="ago" data-at="2026-12-01T10:00:00Z"></span></span></summary>', row)
        self.assertIn("Signed 2026-12-01 10:00 UTC", row)
        self.assertIn("signed 2026-12-01T10:00:00Z, built from commit", site.task_markdown(demo, "g"))
        page = site.page(site.working_files(), None, [], release_document=doc, live_result=LIVE)
        self.assertIn('<link rel="icon" href="favicon.ico">', page)
        # No signing time recorded: nothing is invented.
        (bare, _) = site.model_rows(self.two_releases(), LIVE)
        self.assertNotIn('class="ago"', site.model_html(bare, "g", ""))

    def test_releases_carry_weights_or_the_revisions_of_releases_from_before(self):
        loaded = {"demo": {"accepted": ["demo/a", "demo/b"], "accepted_sequence": 1, "enforce": False,
                           "releases": {"demo/a": {ONE: "a" * 64}, "demo/b": {ONE: "b" * 64}}}}
        base = {"source_commit": "c" * 40, "os": {"name": "x"}, "images": []}
        measured = {"demo/a": dict(base, model_revisions=["d" * 40]),
                    "demo/b": dict(base, weights={"w": {"repository": "r"}}, signed_at="2026-12-02T00:00:00Z")}
        original = site.live.load_models
        site.live.load_models = lambda _: loaded
        try:
            document = site.releases("unused", measurements=measured.get)
        finally:
            site.live.load_models = original
        a, b = document["workloads"]["demo"]["accepted"]
        self.assertEqual((a.get("model_revisions"), "weights" in a), (["d" * 40], False))
        self.assertEqual((b.get("weights"), "model_revisions" in b), ({"w": {"repository": "r"}}, False))
        self.assertEqual((a.get("signed_at"), b.get("signed_at")), (None, "2026-12-02T00:00:00Z"))

    def test_the_markdown_copy_asks_for_the_model_then_gives_the_list_the_check_once_and_the_values(self):
        markdown = site.page_markdown(site.working_files(), None, DOCUMENT, self.live())
        order = ["Ask the person which model they call", "report no step as passed", "## Models", "| `demo/model-1` | runs an accepted release | demo.example.com |",
                 "| `idle/model` | no machine serving now |", "## The check", "**Part 1: the gateway you connect to**", "/v1/aci/sessions?model=MODEL'",
                 "**Part 3, optional: the receipt of one real request**", "## Accepted releases",
                 "| `demo/2026-12-01` |  | `" + "c" * 40 + "` | `" + ONE + "` | `" + "a" * 64 + "` |", "*The specification begins here.*"]
        places = [markdown.index(text) for text in order]
        self.assertEqual(places, sorted(places))
        self.assertEqual(markdown.count("Verify the gateway: carry out every check"), 1)  # the steps are written once
        self.assertIn(site.SITE_URL + "tasks/MODEL_ID.md", markdown)
        past = site.page_markdown(site.working_files(), None)
        self.assertNotIn("## The check", past)  # a past revision carries no current state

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


CANARY = {"schema": "canary-summary/v1", "generated_at": "2026-12-20T05:07:40Z", "watching_since": "2026-12-14",
          "selftest_seen_at": "2026-12-20T03:41:10Z",
          "days": [{"day": f"2026-12-{day}", "probed": True, "selftest": day != 16, "used": False} for day in range(14, 21)],
          "models": [{"model": "demo/model-1", "last_ok_at": "2026-12-20T05:07:12Z", "ok": True},
                     {"model": "other/model", "last_ok_at": "2026-12-19T20:07:00Z", "ok": False}],
          "not_covered": [{"model": "speech/model", "reason": "takes no text"}], "uses": []}


class Canary(unittest.TestCase):
    def used(self):
        summary = json.loads(json.dumps(CANARY))
        summary["uses"] = [{"model": "demo/model-1", "sent_on": "2026-12-18", "first_used_at": "2026-12-18T11:52:40Z", "calls": 214}]
        summary["days"][4]["used"] = True
        return summary

    def section(self, summary):
        page = site.page(site.working_files(), None, [], release_document=DOCUMENT, live_result=LIVE, canary=summary)
        return page, page[page.index('id="canary"'):page.index('id="claims"')]

    def test_the_section_leads_with_a_verdict_and_thirty_days(self):
        _, section = self.section(CANARY)
        self.assertIn('<p class="verdict ok">No decoy key has been used in the 7 days since 2026-12-14.</p>', section)
        self.assertIn('data-at="2026-12-20T03:41:10Z" data-stale="93600"', section)
        cells = site.re.findall(r'<span class="(ok|bad|none)" title="(\d{4}-\d\d-\d\d)', section)
        self.assertEqual(len(cells), 30)
        kinds = {day: kind for kind, day in cells}
        self.assertEqual(cells[-1], ("ok", "2026-12-20"))
        self.assertEqual(kinds["2026-12-16"], "ok")  # a day without a self-test is still a watched day
        self.assertEqual(kinds["2026-12-13"], "none")  # before watching began
        self.assertNotIn("gap", section)
        self.assertNotIn("Decoy keys that were used", section)

    def test_coverage_says_what_is_watched_first_then_what_is_not(self):
        _, section = self.section(CANARY)
        coverage = section[section.index(">Coverage<"):]
        self.assertIn("1 of the 2 models on Phala&#x27;s machines that take text received a decoy within the last hours.",
                      coverage.replace("'", "&#x27;"))
        self.assertIn("Not reached recently: <code>other/model</code>, last at 2026-12-19 20:07 UTC.", coverage)
        self.assertIn("Not covered yet, because they take no text: <code>speech/model</code>.", coverage)
        fine = json.loads(json.dumps(CANARY))
        fine["models"] = fine["models"][:1]
        fine["not_covered"] = []
        _, section = self.section(fine)
        self.assertIn("All 1 models on Phala's machines that take text receive a decoy every hour.", section)

    def test_a_used_key_turns_the_verdict_and_is_listed(self):
        page, section = self.section(self.used())
        self.assertIn('<p class="verdict bad">A decoy key for <code>demo/model-1</code> was used on 2026-12-18.</p>', section)
        self.assertIn('<span class="bad" title="2026-12-18', section)
        self.assertIn("<td>2026-12-18 11:52 UTC</td><td><code>demo/model-1</code></td><td>2026-12-18</td><td>214</td>", section)
        row = page[page.index('id="run-demo-model-1"'):page.index("</details>", page.index('id="run-demo-model-1"'))]
        self.assertIn("A decoy key sent to this model on 2026-12-18 was used", row)
        self.assertIn('<li class="bad"><h4>Canary requests</h4>', row)

    def test_each_model_row_says_how_it_is_covered(self):
        page, _ = self.section(CANARY)
        row = page[page.index('id="run-demo-model-1"'):page.index("</details>", page.index('id="run-demo-model-1"'))]
        self.assertIn('<li class="ok"><h4>Canary requests</h4><p>Every hour a request carrying a decoy AWS key reaches this model, '
                      "the last at 2026-12-20 05:07 UTC. None of its keys has been used.</p>", row)
        other = page[page.index('id="run-other-model"'):page.index("</details>", page.index('id="run-other-model"'))]
        self.assertIn('<li class="part"><h4>Canary requests</h4>', other)

    def test_without_a_summary_nothing_changes(self):
        page = site.page(site.working_files(), None, [], release_document=DOCUMENT, live_result=LIVE)
        self.assertNotIn('id="canary"', page)
        self.assertNotIn("Canary requests</h4>", page)

    def test_the_markdown_copy_and_the_build_carry_it(self):
        markdown = site.page_markdown(site.working_files(), None, DOCUMENT, LIVE, canary=self.used())
        self.assertLess(markdown.index("## Canary requests"), markdown.index("*The specification begins here.*"))
        self.assertIn("| 2026-12-18T11:52:40Z | `demo/model-1` | 2026-12-18 | 214 |", markdown)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "canary.json"
            path.write_text(json.dumps(CANARY))
            names = site.build(Path(tmp) / "out", revisions=[], canary_path=path)
            self.assertIn("canary.json", names)
            path.write_text(json.dumps(dict(CANARY, schema="other")))
            with self.assertRaises(SystemExit):
                site.build(Path(tmp) / "out2", revisions=[], canary_path=path)
