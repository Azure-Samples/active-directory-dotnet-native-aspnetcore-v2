import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import dependencies as d


ROOT = Path(__file__).resolve().parents[1]
CONTENTS = {p: (ROOT / p).read_bytes() for p in d.PROJECTS}
BASE = "b" * 40
REPO = "example/sample"


def release(package, version="99.0.0"):
    return {"version": version, "frameworks": ["netstandard2.0"], "commit": "a" * 40,
            "release": f"https://github.com/{d.PACKAGES[package]}/releases/tag/{version}",
            "sha256": "a" * 64, "url": "https://api.nuget.org/example"}


def plan(base=BASE, contents=CONTENTS, evidence=release, overlap=lambda *args: []):
    return d.make_plan(base, REPO, contents, evidence, lambda r: ("master", base), overlap)


class Discovery(unittest.TestCase):
    def test_inventory_accepts_real_sdk_and_classic_projects(self):
        packages = {p: d.inventory(data, p) for p, data in CONTENTS.items()}
        classic = next(p for p in packages if p.startswith("2.") and "TodoListClient" in p)
        self.assertIn(d.CLIENT + ".Extensions.Msal", packages[classic])
        self.assertNotIn("Newtonsoft.Json", packages[classic])
        self.assertEqual(set(d.PACKAGES), set.union(*(set(v) for v in packages.values())))

    def test_latest_listed_stable_across_registration_pages(self):
        prefix = f"{d.REG}/{d.CLIENT.lower()}/"
        def leaf(v, listed=True):
            return {"catalogEntry": {"id": d.CLIENT, "version": v, "listed": listed}}
        pages = {prefix + "index.json": {"count": 2, "items": [
            {"count": 2, "items": [leaf("1.2.0"), leaf("1.11.0")]},
            {"@id": prefix + "page/2.json"}]},
            prefix + "page/2.json": {"count": 2, "items": [leaf("2.0.0", False), leaf("3.0.0-rc.1")]}}
        self.assertEqual("1.11.0", d.newest(d.CLIENT, pages.__getitem__))
        pages[prefix + "page/2.json"]["count"] += 1
        with self.assertRaisesRegex(d.Blocked, "incomplete"):
            d.newest(d.CLIENT, pages.__getitem__)

    def test_source_commit_must_match_published_tag(self):
        commit = "a" * 40
        nuspec = (f'<package><metadata><id>{d.CLIENT}</id><version>1.0.0</version>'
                  f'<repository type="git" url="https://github.com/{d.MSAL}.git" '
                  f'commit="{commit}"/></metadata></package>')
        package = io.BytesIO()
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr(d.CLIENT + ".nuspec", nuspec)
            archive.writestr("lib/net462/msal.dll", b"dll")
            archive.writestr("lib/net9.0/_._", b"")
        stable = {"tag_name": "1.0.0", "draft": False, "prerelease": False, "published_at": "2025"}
        with patch.object(d, "newest", return_value="1.0.0"), \
             patch.object(d, "fetch", return_value=package.getvalue()), \
             patch.object(d, "github", side_effect=[
                 stable, {"object": {"type": "tag", "sha": BASE}}, {"object": {"type": "commit", "sha": commit}},
                 stable, {"object": {"type": "commit", "sha": BASE}}]):
            self.assertEqual(["net462"], d.published(d.CLIENT)["frameworks"])
            with self.assertRaisesRegex(d.Blocked, "differs"):
                d.published(d.CLIENT)

    def test_current_overlap_and_updates(self):
        latest = plan()
        self.assertEqual("update", latest["status"])
        self.assertEqual(set(d.PROJECTS), d.selected(latest["changes"]))
        current = {}
        for path, data in CONTENTS.items():
            for package in d.inventory(data, path):
                data = d.pattern(package).sub(lambda m: m[1] + b"99.0.0" + m[3], data)
            current[path] = data
        noop = plan(contents=current, overlap=lambda *_: self.fail("no candidate to compare"))
        self.assertEqual(("skip", "current"), (noop["status"], noop["reason"]))
        dup = plan(overlap=lambda repo, branch, paths: [30] if paths == set(d.PROJECTS) else [])
        self.assertEqual(("skip", "overlap", [30]), (dup["status"], dup["reason"], dup["overlap"]))

    def test_overlap_uses_file_paths_even_for_renames(self):
        p = next(iter(CONTENTS))
        pull = {"number": 7, "head": {"sha": BASE}}
        with patch.object(d, "github", side_effect=[[pull], dict(pull, changed_files=1),
                                                   [{"filename": "other", "previous_filename": p}]]):
            self.assertEqual([7], d.overlaps(REPO, "master", {p}))
        with patch.object(d, "github", side_effect=[[pull], dict(pull, changed_files=2), []]):
            with self.assertRaisesRegex(d.Blocked, "incomplete PR"):
                d.overlaps(REPO, "master", {p})

    def test_unavailable_evidence_stale_base_and_runtime_drop_block(self):
        with self.assertRaises(OSError):
            plan(evidence=lambda p: (_ for _ in ()).throw(OSError("offline")))
        with self.assertRaisesRegex(d.Blocked, "remote default branch"):
            d.make_plan(BASE, REPO, CONTENTS, release, lambda r: ("master", "a" * 40))
        with self.assertRaisesRegex(d.Blocked, "runtime migration"):
            plan(evidence=lambda p: dict(release(p), frameworks=["net8.0"]))
        with self.assertRaisesRegex(d.Blocked, "downgrade"):
            plan(evidence=lambda p: release(p, "1.0.0"))


class Candidate(unittest.TestCase):
    def setUp(self):
        runs = ROOT / "maintenance" / ".test-runs"
        runs.mkdir(exist_ok=True)
        scratch = tempfile.TemporaryDirectory(dir=runs)
        self.addCleanup(scratch.cleanup)
        self.repo = Path(scratch.name)
        previous = Path.cwd()
        os.chdir(self.repo)
        self.addCleanup(os.chdir, previous)
        for path, data in CONTENTS.items():
            f = Path(path)
            f.parent.mkdir(parents=True)
            f.write_bytes(data)
        self.git("init", "--quiet")
        self.git("config", "core.autocrlf", "true")
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "base")
        self.base = self.git("rev-parse", "HEAD").strip().decode()
        self.plan = plan(base=self.base)

    def git(self, *args):
        return subprocess.check_output(["git", *args], stderr=subprocess.PIPE)

    def test_apply_and_independent_check_before_and_after_staging(self):
        d.apply(self.plan)
        d.check(self.plan, self.base)
        self.git("add", "-u")
        d.check(self.plan, self.base)
        for p in d.PROJECTS:
            self.assertEqual({"99.0.0"}, set(d.inventory(Path(p).read_bytes(), p).values()))

    def test_extra_content_in_selected_project_rejected(self):
        d.apply(self.plan)
        path = Path(next(iter(d.PROJECTS)))
        path.write_bytes(path.read_bytes().replace(b"Newtonsoft.Json", b"Other.Json"))
        with self.assertRaisesRegex(d.Blocked, "non-version edit"):
            d.check(self.plan, self.base)

    def test_index_only_unapproved_edits_are_rejected(self):
        d.apply(self.plan)
        path = Path(next(iter(d.PROJECTS)))
        approved = path.read_bytes()
        path.write_bytes(approved + b"<!-- unapproved -->\n")
        self.git("add", "-u")
        path.write_bytes(approved)
        with self.assertRaisesRegex(d.Blocked, "mixed staged"):
            d.check(self.plan, self.base)

    def test_partial_or_out_of_scope_candidate_rejected(self):
        with self.assertRaisesRegex(d.Blocked, "file set"):
            d.check(self.plan, self.base)
        d.apply(self.plan)
        Path("other").write_text("extra")
        with self.assertRaisesRegex(d.Blocked, "untracked"):
            d.check(self.plan, self.base)
        self.git("add", ".")
        with self.assertRaisesRegex(d.Blocked, "out-of-policy"):
            d.check(self.plan, self.base)

    def test_tampered_instructions_and_stale_apply_rejected(self):
        self.plan["changes"][0]["path"] = "../outside"
        with self.assertRaisesRegex(d.Blocked, "instructions differ"):
            d.apply(self.plan)
        self.plan = plan(base=self.base)
        path = Path(next(iter(d.PROJECTS)))
        path.write_bytes(path.read_bytes() + b"\n")
        with self.assertRaisesRegex(d.Blocked, "differs from base"):
            d.apply(self.plan)

    def test_blocked_plan_is_machine_readable(self):
        with patch.object(d, "make_plan", side_effect=d.Blocked("network unavailable")), \
             contextlib.redirect_stdout(io.StringIO()):
            result = d.main(["plan", "--output", "plan.json", "--repo", REPO])
        self.assertNotEqual(0, result)
        blocked = json.loads(Path("plan.json").read_text())
        self.assertEqual(("blocked", self.base), (blocked["status"], blocked["base"]))

    def test_publication_recheck_stops_on_new_overlap(self):
        # Keep the plan out of the candidate repository, as the real workflow does.
        with tempfile.TemporaryDirectory(dir=self.repo.parent) as output:
            path = Path(output) / "plan.json"
            path.write_text(json.dumps(self.plan))
            d.apply(self.plan)
            overlap = plan(base=self.base, overlap=lambda *_: [17])
            with patch.object(d, "make_plan", return_value=overlap), \
                 contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(1, d.main(["recheck", "--plan", str(path), "--base",
                                            self.base, "--repo", REPO]))


if __name__ == "__main__":
    unittest.main()
