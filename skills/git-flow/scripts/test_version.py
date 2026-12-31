"""Exercise the version CLI against temporary local Git repositories."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("version.py")
ENV = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")


class VersionTests(unittest.TestCase):
    def calculate(
        self, mode, bump=None, branch=None, base="2.4.7", branches=(), other_tag=None,
        *, missing_tag=None, changed_tag=None, local_tag=None, base_alias=None, earlier_tag=None,
        shallow=False,
    ):
        with tempfile.TemporaryDirectory(prefix="git-flow-version-") as temp:
            root = Path(temp)
            repo, remote = root / "repo", root / "remote.git"

            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", str(repo), *args], env=ENV, text=True,
                    stderr=subprocess.PIPE,
                ).strip()

            subprocess.run(
                ["git", "init", "--quiet", "--bare", str(remote)],
                env=ENV, check=True, capture_output=True,
            )
            subprocess.run(
                ["git", "init", "--quiet", "--initial-branch=fixture", str(repo)],
                env=ENV, check=True, capture_output=True,
            )
            git("config", "user.name", "Version Test")
            git("config", "user.email", "version-test@example.invalid")
            git("commit", "--quiet", "--allow-empty", "-m", "baseline")
            if earlier_tag:
                git("tag", earlier_tag)
                git("commit", "--quiet", "--allow-empty", "-m", "later production commit")
            git("tag", base)
            if base_alias:
                # An annotated alias has its own object but peels to the same commit.
                git("tag", "-a", base_alias, "-m", "historical spelling")
            git("remote", "add", "origin", str(remote))
            tags = [name for name in (base, earlier_tag, base_alias) if name]
            git("push", "--quiet", "--no-follow-tags", "origin", "HEAD:refs/heads/master", *tags)
            if branches or other_tag:
                # Keep these refs off production so they cannot advance the release baseline.
                git("commit", "--quiet", "--allow-empty", "-m", "unreleased")
                refs = [f"HEAD:refs/heads/{name}" for name in branches]
                if other_tag:
                    git("tag", "-a", other_tag, "-m", "reserved tag")
                    refs.append(f"refs/tags/{other_tag}")
                git("push", "--quiet", "--no-follow-tags", "origin", *refs)
            if shallow:
                clone = root / "shallow"
                git("clone", "-q", "--depth=1", "--branch", "master", remote.as_uri(), str(clone))
                repo = clone
                git("fetch", "-q", "--tags", "origin")
                self.assertEqual("true", git("rev-parse", "--is-shallow-repository"))
                self.assertIn(earlier_tag, git("tag").splitlines())
                self.assertNotIn(earlier_tag, git("tag", "--merged", "origin/master").splitlines())
            # Make selected local tags incomplete or divergent after publishing the fixture.
            if missing_tag:
                git("tag", "-d", missing_tag)
            if changed_tag:
                git("tag", "-f", "-a", changed_tag, "-m", "local replacement")
            if local_tag:
                git("tag", local_tag)
            before = git("for-each-ref", "--format=%(refname) %(objectname)")
            remote_before = git("ls-remote", "origin")
            command = [
                sys.executable, str(SCRIPT), mode, "--repo", str(repo),
                "--remote", "origin", "--production", "master",
            ]
            if bump:
                command += ["--bump", bump]
            if branch:
                command += ["--branch", branch]
            result = subprocess.run(command, env=ENV, capture_output=True, text=True)
            self.assertEqual(before, git("for-each-ref", "--format=%(refname) %(objectname)"))
            self.assertEqual(remote_before, git("ls-remote", "origin"))
            self.assertEqual("", git("status", "--porcelain"))
            return result

    def assert_candidate(self, expected, **kwargs):
        result = self.calculate(**kwargs)
        self.assertEqual(0, result.returncode, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(expected, data["candidate"])
        self.assertEqual("ok", data["status"], data)
        return data

    def test_hotfix_creation_and_finish_use_different_baselines(self):
        branches = ("hotfix/1.0.1", "hotfix/1.0.99", "release/1.0.1")
        self.assert_candidate("hotfix/1.0.100", mode="create-hotfix", base="1.0.0", branches=branches)
        for base, source, expected in [
            ("1.0.0", "hotfix/1.0.99", "1.0.1"),
            ("1.0.1", "hotfix/1.0.1", "1.0.2"),
        ]:
            with self.subTest(base=base):
                self.assert_candidate(
                    expected, mode="finish-hotfix", bump="patch", base=base,
                    branch=source, branches=branches,
                )

    def test_finish_ignores_unrelated_branches(self):
        for mode, source, base, expected, other in [
            ("finish-feature", "feature/product", "0.9.6", "0.9.7", "hotfix/0.9.7"),
            ("finish-feature", "feature/book", "0.6.0", "0.6.1", "hotfix/0.6.1"),
            ("finish-feature", "feature/docs", "1.0.0", "1.0.1", "release/1.0.1"),
            ("finish-hotfix", "hotfix/1.0.99", "1.0.0", "1.0.1", "release/1.0.1"),
            ("finish-release", "release/1.0.1", "1.0.0", "1.0.1", "hotfix/1.0.1"),
        ]:
            with self.subTest(source=source, other=other):
                self.assert_candidate(
                    expected, mode=mode, branch=source, base=base, bump="patch",
                    branches=(source, other, "hotfix/9.0.0"),
                )

    def test_existing_remote_tag_off_production_still_blocks(self):
        for mode, source in [
            ("finish-feature", "feature/docs"), ("finish-hotfix", "hotfix/2.4.9"),
            ("finish-release", "release/2.4.8"), ("create-release", "release/2.4.8"),
        ]:
            with self.subTest(mode=mode):
                result = self.calculate(
                    mode, branch=source, bump="patch" if mode.startswith("finish-") else None,
                    other_tag="2.4.8",
                )
                self.assertEqual(2, result.returncode)
                error = json.loads(result.stderr)
                self.assertEqual("error", error["status"])
                self.assertIn("remote tag 2.4.8 already exists", error["reason"])

    def test_creation_still_checks_remote_branch_names(self):
        for mode, source, other in [
            ("create-hotfix", None, "hotfix/3.0.0"),
            ("create-release", "release/2.4.8", "hotfix/2.4.8"),
        ]:
            with self.subTest(mode=mode):
                result = self.calculate(mode, branch=source, branches=(other,))
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertEqual("needs_review", json.loads(result.stdout)["status"])
        result = self.calculate(
            "create-release", branch="release/2.4.8", branches=("release/2.4.8",),
        )
        self.assertEqual(2, result.returncode)
        self.assertIn("release branch already exists", json.loads(result.stderr)["reason"])

    def test_finish_uses_assessed_level_instead_of_branch_type(self):
        for mode, branch, bump, expected in [
            ("finish-feature", "feature/docs", "patch", "2.4.8"),
            ("finish-feature", "feature/parser", "major", "3.0.0"),
            ("finish-hotfix", "hotfix/2.4.8", "minor", "2.5.0"),
            ("finish-hotfix", "hotfix/2.4.8", "major", "3.0.0"),
        ]:
            with self.subTest(mode=mode, bump=bump):
                self.assert_candidate(expected, mode=mode, branch=branch, bump=bump)

    def test_zero_versions_use_the_level_selected_by_project_policy(self):
        for base, bump, expected in [
            ("0.0.3", "patch", "0.0.4"),
            ("0.0.3", "minor", "0.1.0"),
            ("0.3.8", "minor", "0.4.0"),
            ("0.3.8", "major", "1.0.0"),
        ]:
            with self.subTest(base=base, bump=bump):
                self.assert_candidate(expected, mode="finish-feature", bump=bump, base=base)

    def test_all_finish_modes_require_an_assessed_level(self):
        for mode in ["finish-feature", "finish-hotfix", "finish-release"]:
            with self.subTest(mode=mode):
                result = self.calculate(mode, branch="release/2.5.0")
                self.assertEqual(2, result.returncode)
                self.assertEqual("error", json.loads(result.stderr)["status"])

    def test_release_rejects_target_below_required_level(self):
        result = self.calculate("finish-release", bump="major", branch="release/2.5.0")
        self.assertEqual(2, result.returncode)
        self.assertTrue(result.stderr.lstrip().startswith("{"), result.stderr)
        self.assertEqual("error", json.loads(result.stderr)["status"])

    def test_release_preserves_a_sufficient_explicit_target(self):
        self.assert_candidate(
            "3.2.0", mode="finish-release", bump="major", branch="release/3.2.0",
        )

    def assert_rejected(self, reason, **kwargs):
        result = self.calculate(**kwargs)
        self.assertEqual(2, result.returncode, result.stdout)
        error = json.loads(result.stderr)
        self.assertEqual("error", error["status"])
        self.assertIn(reason, error["reason"])

    def test_finish_ignores_only_lower_tag_discrepancies(self):
        for field in ("missing_tag", "changed_tag"):
            with self.subTest(field=field):
                self.assert_candidate(
                    "2.10.1", mode="finish-feature", branch="fix/report", bump="patch",
                    base="2.10.0", other_tag="2.9.9", **{field: "2.9.9"},
                )
        self.assert_rejected(
            "differs from remote", mode="create-hotfix", other_tag="1.0.0", missing_tag="1.0.0",
        )

    def test_finish_checks_possible_bases_and_skips_known_unmerged_tags(self):
        self.assert_candidate(
            "2.4.8", mode="finish-hotfix", bump="patch", other_tag="3.0.0",
        )
        for field, name in [("missing_tag", "3.0.0"), ("changed_tag", "3.0.0"),
                            ("changed_tag", "2.4.7"), ("missing_tag", "2.4.7")]:
            with self.subTest(field=field, name=name):
                self.assert_rejected(
                    "differs from remote", mode="finish-hotfix", bump="patch",
                    other_tag="3.0.0", **{field: name},
                )

    def test_finish_branch_mode_and_optional_branch(self):
        for mode, branch in [
            ("finish-feature", "release/2.5.0"), ("finish-hotfix", "release/2.5.0"),
            ("finish-feature", "refs/heads/release/2.5.0"),
            ("finish-feature", "hotfix/2.4.8"), ("finish-hotfix", "feature/home"),
            ("finish-hotfix", "fix/item"), ("finish-hotfix", "refs/heads/fix/item"),
            ("finish-release", "fix/item"),
        ]:
            with self.subTest(mode=mode, branch=branch):
                self.assert_rejected("mode", mode=mode, branch=branch, bump="patch")
        self.assert_candidate("2.4.8", mode="finish-feature", branch="fix/report", bump="patch")
        for mode, branch in [
            ("finish-feature", "refs/heads/fix/item"),
            ("finish-hotfix", "refs/heads/hotfix/2.4.9"),
        ]:
            with self.subTest(mode=mode, branch=branch):
                self.assert_candidate("2.4.8", mode=mode, branch=branch, bump="patch")
        self.assert_candidate("2.4.8", mode="finish-hotfix", bump="patch")
        self.assert_rejected("release mode", mode="finish-release", bump="patch")

    def test_canonical_release_targets_and_legacy_history(self):
        for mode, branch in [
            ("finish-release", "release/02.4.8"), ("finish-release", "release/2.04.8"),
            ("create-release", "release/2.4.08"),
        ]:
            with self.subTest(mode=mode, branch=branch):
                self.assert_rejected("X.Y.Z", mode=mode, branch=branch, bump="patch")
        self.assert_candidate("2.4.8", mode="finish-feature", base="02.4.7", bump="patch")

    def test_base_aliases_depend_on_production_commit(self):
        for field in ("other_tag", "base_alias"):
            with self.subTest(field=field):
                self.assert_candidate("2.4.8", mode="finish-feature", bump="patch", **{field: "02.4.7"})
        self.assert_rejected(
            "ambiguous", mode="finish-feature", bump="patch", earlier_tag="02.4.7",
        )
        self.assert_rejected(
            "differs from remote", mode="finish-feature", bump="patch",
            other_tag="02.4.7", missing_tag="02.4.7",
        )

    def test_shallow_history_cannot_exclude_a_possible_base(self):
        for name in ("02.4.7", "2.5.0"):
            with self.subTest(name=name):
                self.assert_rejected(
                    "shallow", mode="finish-feature", bump="patch", earlier_tag=name, shallow=True,
                )
        self.assert_candidate(
            "2.4.8", mode="finish-feature", bump="patch", earlier_tag="2.3.0", shallow=True,
        )

    def test_only_finish_checks_local_candidate_occupancy(self):
        for name in ("2.4.8", "02.4.8"):
            with self.subTest(name=name):
                self.assert_candidate(
                    "2.4.8", mode="create-release", branch="release/2.4.8", local_tag=name,
                )
                self.assert_rejected(
                    name, mode="finish-release", branch="release/2.4.8", bump="patch", local_tag=name,
                )

    def test_numeric_tag_alias_cannot_bypass_occupancy(self):
        self.assert_rejected(
            "X.Y.Z", mode="finish-release", branch="release/02.4.8", bump="patch",
            other_tag="2.4.8",
        )
        for field in ("local_tag", "other_tag"):
            with self.subTest(field=field):
                self.assert_rejected(
                    "02.4.8", mode="finish-feature", bump="patch", **{field: "02.4.8"},
                )
        self.assert_rejected(
            "02.4.8", mode="create-release", branch="release/2.4.8", other_tag="02.4.8",
        )

    def test_prefixed_history_preserves_ref_names_and_numeric_candidates(self):
        for mode, branch, bump, candidate in [
            ("create-hotfix", None, None, "hotfix/3.0.2"),
            ("create-release", "release/3.1.0", None, "3.1.0"),
            ("finish-feature", "feature/helper", "major", "4.0.0"),
            ("finish-hotfix", "hotfix/3.0.2", "patch", "3.0.2"),
            ("finish-release", "release/3.1.0", "minor", "3.1.0"),
        ]:
            with self.subTest(mode=mode):
                data = self.assert_candidate(
                    candidate, mode=mode, branch=branch, bump=bump, base="v3.0.1",
                )
                self.assertEqual("v3.0.1", data["base_tag"])

    def test_mixed_history_orders_numbers_and_checks_production_aliases(self):
        for earlier, later in [("2.9.9", "v2.10.0"), ("v2.9.9", "2.10.0")]:
            with self.subTest(earlier=earlier):
                self.assert_candidate(
                    "2.10.1", mode="finish-feature", bump="patch", base=later, earlier_tag=earlier,
                )
        for mode, bump, candidate in [
            ("create-hotfix", None, "hotfix/2.4.8"), ("finish-feature", "patch", "2.4.8"),
        ]:
            with self.subTest(mode=mode):
                data = self.assert_candidate(
                    candidate, mode=mode, bump=bump, base="v2.4.7", base_alias="2.4.7",
                )
                self.assertEqual("2.4.7", data["base_tag"])
        self.assert_rejected(
            "ambiguous", mode="finish-feature", bump="patch", earlier_tag="v2.4.7",
        )
        self.assert_rejected(
            "differs from remote", mode="finish-feature", bump="patch",
            base_alias="v2.4.7", missing_tag="v2.4.7",
        )
        self.assert_rejected(
            "shallow", mode="finish-feature", bump="patch", earlier_tag="v2.5.0", shallow=True,
        )

    def test_prefixed_candidate_is_reserved_by_numeric_value(self):
        self.assert_rejected(
            "remote tag v2.4.8 already exists", mode="create-release",
            branch="release/2.4.8", other_tag="v2.4.8",
        )
        self.assert_rejected(
            "remote tag v2.4.8 already exists", mode="finish-feature", bump="patch",
            other_tag="v2.4.8",
        )
        self.assert_rejected(
            "local tag v2.4.8 already exists", mode="finish-hotfix", bump="patch",
            local_tag="v2.4.8",
        )

    def test_prefix_is_only_for_historical_tags(self):
        self.assert_candidate(
            "hotfix/2.4.8", mode="create-hotfix", branches=("hotfix/v2.4.9",),
        )
        self.assert_rejected("X.Y.Z", mode="create-release", branch="release/v2.5.0")
        for name in ("V3.0.0", "vv3.0.0", "v3.0.0-rc.1", "v3.0.0+build"):
            with self.subTest(name=name):
                self.assert_candidate(
                    "2.4.8", mode="finish-feature", bump="patch", base_alias=name,
                )

    def test_branch_creation_keeps_its_existing_contract(self):
        self.assert_candidate("hotfix/2.4.8", mode="create-hotfix")
        self.assert_candidate("2.5.0", mode="create-release", branch="release/2.5.0")


if __name__ == "__main__":
    unittest.main()
