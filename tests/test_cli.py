from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).resolve().parents[1] / "release_stock.py"


class Cli(unittest.TestCase):
    def call(self, release, *args):
        return subprocess.run([sys.executable, str(CLI), "-", "--tag", "v1", "--expect",
                               "tool.zip", "--json", *args],
                              input=json.dumps(release), capture_output=True, text=True, timeout=10)

    def asset(self, size=42, state="uploaded", name="tool.zip"):
        return dict(name=name, state=state, size=size)

    def release(self, assets, draft=True, tag="v1"):
        return dict(tag_name=tag, draft=draft, assets=assets)

    def test_draft_with_exact_nonempty_names(self):
        p = self.call(self.release([self.asset()]), "--require-draft")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["status"], "draft")

    def test_requires_explicit_assets_with_exact_names(self):
        p = self.call(self.release([self.asset(name="Tool.zip")]), "--expect", "tool-linux.zip")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(json.loads(p.stdout)["findings"], [
            {"issue": "missing-asset", "name": "tool.zip"},
            {"issue": "missing-asset", "name": "tool-linux.zip"},
        ])

    def test_ignores_unfinished_upload(self):
        p = self.call(self.release([self.asset(3, "starter")]))
        self.assertEqual(p.returncode, 1)
        self.assertEqual(json.loads(p.stdout)["findings"][0]["issue"], "asset-not-uploaded")

    def test_empty_and_wrong_tag(self):
        p = self.call(self.release([self.asset(0)], tag="v2"))
        self.assertEqual(p.returncode, 1)
        self.assertEqual([x["issue"] for x in json.loads(p.stdout)["findings"]], ["wrong-tag", "empty-asset"])

    def test_published_can_be_audited_but_cannot_pass_draft_gate(self):
        release = self.release([self.asset()], draft=False)
        self.assertEqual(self.call(release).returncode, 0)
        p = self.call(release, "--require-draft")
        self.assertEqual(p.returncode, 1)
        self.assertEqual(json.loads(p.stdout)["findings"], [{"issue": "not-draft"}])

    def test_missing_assets_key_and_duplicates_are_bad_evidence(self):
        for release in ({"tag_name": "v1", "draft": True}, self.release([self.asset(), self.asset()])):
            self.assertEqual(self.call(release).returncode, 2)

    def test_file_input_and_plain_output(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "release.json"
            f.write_text(json.dumps(self.release([])), encoding="utf-8")
            p = subprocess.run([sys.executable, str(CLI), str(f), "--tag", "v1", "--expect", "tool.zip"],
                               capture_output=True, text=True, timeout=10)
            self.assertEqual(p.returncode, 1)
            self.assertIn("missing-asset", p.stdout)

    def test_staged_file_detects_mixed_build_with_same_size_and_name(self):
        with tempfile.TemporaryDirectory() as d:
            local = Path(d) / "staged package.zip"
            local.write_bytes(b"new")
            asset = self.asset(size=3)
            asset["digest"] = "sha256:" + sha256(b"old").hexdigest()
            release = self.release([asset], draft=False)
            self.assertEqual(self.call(release).returncode, 0)
            options = ("--staged-file", f"tool.zip={local}")
            bad = self.call(release, *options)
            self.assertEqual(bad.returncode, 1, bad.stderr)
            self.assertEqual(json.loads(bad.stdout)["findings"][0]["issue"], "asset-digest-mismatch")
            asset["digest"] = "sha256:" + sha256(b"new").hexdigest()
            good = self.call(release, *options)
            self.assertEqual(good.returncode, 0, good.stderr)
            self.assertEqual(json.loads(good.stdout)["ready"][0]["digest"], asset["digest"])
            for invalid in (None, "", "sha512:123", "sha256:nope"):
                with self.subTest(digest=invalid):
                    asset["digest"] = invalid
                    missing = self.call(release, *options)
                    self.assertEqual(missing.returncode, 1, missing.stderr)
                    self.assertEqual(json.loads(missing.stdout)["findings"][0]["issue"], "asset-digest-unavailable")

    def test_staged_set_must_cover_all_expected_names(self):
        release = self.release([self.asset()])
        for mappings in (("tool.zip=unused", "--expect", "other.zip"),
                         ("other.zip=unused",), ("tool.zip",),
                         ("tool.zip=one", "--staged-file", "tool.zip=two")):
            with self.subTest(mappings=mappings):
                self.assertEqual(self.call(release, "--staged-file", *mappings).returncode, 2)
