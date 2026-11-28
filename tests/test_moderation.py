"""Focused checks for bot-only eligibility and exact-commit moderation decisions."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from subprocess import CalledProcessError, CompletedProcess
from unittest.mock import patch

from moderation import assess, moderate, verify_catalog
from test_templates import copy_template


SHA = "a" * 40


class SubmissionEligibilityTest(unittest.TestCase):
    def test_one_bot_directory_is_eligible(self):
        self.assertEqual(
            assess.classify_paths(["bots/python/NewBot/NewBot.json", "bots/python/NewBot/src/NewBot.py"]),
            ("bots/python/NewBot", ""),
        )

    def test_mixed_or_protected_paths_go_to_human(self):
        for paths in (
            ["bots/python/NewBot/src/NewBot.py", ".github/workflows/moderate.yml"],
            ["bots/index.json"],
            ["bots/banned.json"],
            ["bots/python/One/One.py", "bots/python/Two/Two.py"],
        ):
            with self.subTest(paths=paths):
                self.assertIsNone(assess.classify_paths(paths)[0])

    def test_restricted_source_and_extra_launcher_need_human(self):
        with tempfile.TemporaryDirectory() as temp:
            bot = Path(temp) / "Example"
            bot.mkdir()
            (bot / "Example.py").write_text("import subprocess\n", encoding="utf-8")
            (bot / "extra.sh").write_text("#!/bin/sh\n", encoding="utf-8")
            self.assertTrue(assess.scan_source(bot))
            self.assertTrue(assess.scan_files(bot))

    def test_official_starters_have_reviewable_launchers(self):
        for platform in assess.PLATFORMS:
            with self.subTest(platform=platform):
                bot = assess.ROOT / "templates" / platform / "StarterBot"
                self.assertEqual(assess.check_launchers(platform, "StarterBot", bot), [])
                self.assertEqual(assess.check_project(platform, "StarterBot", bot), [])
                self.assertEqual(assess.scan_source(bot), [])
                self.assertEqual(assess.scan_files(bot), [])

    def test_RBC040_IntegrationNegative_a_csharp_project_that_differs_from_the_template_needs_human(self):
        with tempfile.TemporaryDirectory() as temp:
            bot = copy_template(Path(temp), "csharp", "Sharp")
            self.assertEqual(assess.check_project("csharp", "Sharp", bot), [], "the renamed template is trusted")
            project = bot / "Sharp.csproj"
            project.write_text(project.read_text(encoding="utf-8").replace("<Nullable>enable</Nullable>", "<Nullable>disable</Nullable>"), encoding="utf-8")
            self.assertEqual(["Sharp.csproj differs from the trusted template project"], assess.check_project("csharp", "Sharp", bot))

    def test_container_failure_escalates_but_bot_failure_requests_changes(self):
        bot = assess.ROOT / "templates" / "java" / "StarterBot"
        for exit_code, expected in ((125, "escalate"), (1, "reject")):
            with self.subTest(exit_code=exit_code), patch.object(
                assess.subprocess, "run", return_value=CompletedProcess([], exit_code, "", "failure")
            ):
                self.assertEqual(assess.run_battle(bot, "StarterBot", "1.0.0").kind, expected)


class ModeratorChangeAssessmentTest(unittest.TestCase):
    """Run assess() against real commits in a self-contained, published Rumble."""

    def setUp(self):
        # Two template bots and a team, independent of the live bots, published by their owner.
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.git("init", "-q")
        shutil.copy(assess.ROOT / ".gitattributes", self.root / ".gitattributes")
        for name in ("Lone", "Alpha"):
            copy_template(self.root, "python", name)
        team = self.root / "bots" / "python" / "AlphaTeam"
        team.mkdir()
        # Bytes, not text: writing text on Windows would give Windows line endings, which bots may not have.
        (team / "AlphaTeam.json").write_bytes(json.dumps(
            {"name": "AlphaTeam", "version": "1.0.0", "authors": ["Test"], "license": "Apache-2.0",
             "teamMembers": ["Alpha 1.0.0", "Alpha 1.0.0"]}).encode("utf-8") + b"\n")
        self.write_banned()
        self.generate("owner")
        self.base = self.commit("fixture")
        # The fixture's bots were merged just now; the other tests judge a later day, so the daily rule stays out of them.
        self.later = datetime.now(UTC) + timedelta(days=2)
        clock = patch.object(assess, "now", lambda: self.later)
        clock.start()
        self.addCleanup(clock.stop)

    def write_banned(self, owners=(), bots=()):
        banned = {"bannedOwners": [{"account": account} for account in owners],
                  "disqualifiedBots": [{"bot": bot} for bot in bots]}
        (self.root / "bots" / "banned.json").write_bytes(json.dumps(banned).encode("utf-8") + b"\n")

    def generate(self, owner):
        subprocess.run([sys.executable, str(assess.ROOT / "scripts" / "validate_bot.py"), "--root", str(self.root),
                        "--owner", owner, "--generate"], check=True, capture_output=True)

    def assess_head(self, owner="moderator"):
        head = self.commit("change")
        with patch.object(assess, "ROOT", self.root):
            return assess.assess(self.base, head, owner)

    def assess_removal(self, bot_path, owner="moderator"):
        self.git("rm", "-rq", bot_path)
        return self.assess_head(owner)

    def tearDown(self):
        self.temporary.cleanup()

    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *args],
                              cwd=self.root, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def test_removing_one_bot_goes_to_moderators(self):
        verdict = self.assess_removal("bots/python/Lone")
        self.assertEqual(("escalate", "Moderator change needs review: removed bots/python/Lone"),
                         (verdict.kind, verdict.reason))

    def test_removing_a_team_member_is_rejected(self):
        verdict = self.assess_removal("bots/python/Alpha")
        self.assertEqual("reject", verdict.kind)
        self.assertIn("unknown team member `Alpha 1.0.0`", verdict.reason)

    def test_disqualifying_and_removing_a_team_member_is_rejected(self):
        self.write_banned(bots=["Alpha"])
        verdict = self.assess_removal("bots/python/Alpha")
        self.assertEqual("reject", verdict.kind)
        self.assertIn("unknown team member `Alpha 1.0.0`", verdict.reason)

    def test_disqualifying_goes_to_moderators(self):
        self.write_banned(bots=["Alpha"])
        verdict = self.assess_head()
        self.assertEqual(("escalate", "Moderator change needs review: banned.json changed"),
                         (verdict.kind, verdict.reason))

    def test_a_removal_is_not_judged_by_its_authors_governance(self):
        self.write_banned(owners=["moderator"])
        self.base = self.commit("ban the account")
        self.assertEqual("escalate", self.assess_removal("bots/python/Lone").kind)

    def test_restoring_a_disqualified_bot_that_was_removed_goes_to_moderators(self):
        lone = self.root / "bots" / "python" / "Lone"
        saved = self.root.parent / f"{self.root.name}-Lone"
        shutil.copytree(lone, saved)
        self.addCleanup(shutil.rmtree, saved, True)
        self.git("rm", "-rq", "bots/python/Lone")
        self.write_banned(bots=["Lone"])
        self.generate("moderator")
        self.base = self.commit("disqualify and remove Lone")

        shutil.copytree(saved, lone)  # the exact bytes of the disqualified version
        verdict = self.assess_head(owner="someone")
        self.assertEqual("escalate", verdict.kind)
        self.assertIn("Lone 1.0.0 matches an existing catalog entry", verdict.reason)

    def new_version_of_lone(self):
        config = self.root / "bots" / "python" / "Lone" / "Lone.json"
        data = json.loads(config.read_bytes())
        data["version"] = "1.0.1"
        config.write_bytes(json.dumps(data).encode("utf-8") + b"\n")

    def merged_at(self):
        """When the fixture's bots were merged; the daily rule's tests judge that same UTC day, even across midnight."""
        return datetime.fromisoformat(self.git("log", "-1", "--format=%cI", self.base)).astimezone(UTC)

    def test_RBC039_IntegrationNegative_a_second_published_version_on_the_same_utc_day_is_refused(self):
        # Lone was merged just now, so a new version today is refused and says from when it can be sent.
        self.later = self.merged_at()
        self.new_version_of_lone()
        verdict = self.assess_head(owner="owner")
        self.assertEqual("reject", verdict.kind)
        self.assertIn("Lone already got a published version today", verdict.reason)
        tomorrow = (datetime.fromisoformat(self.git("log", "-1", "--format=%cI", self.base)).astimezone(UTC) + timedelta(days=1)).date()
        self.assertIn(f"From {tomorrow.isoformat()} 00:00 UTC, close and reopen this pull request", verdict.reason)

    def test_RBC039_IntegrationPositive_a_new_version_on_a_later_utc_day_goes_on_to_the_other_checks(self):
        self.new_version_of_lone()
        # This repository has no templates; the launcher and project comparisons have tests of their own.
        with patch.object(assess, "run_battle", return_value=assess.Verdict("clean", "battle passed")) as battle, \
                patch.object(assess, "check_launchers", return_value=[]), patch.object(assess, "check_project", return_value=[]):
            verdict = self.assess_head(owner="owner")
        self.assertEqual(("clean", "battle passed"), (verdict.kind, verdict.reason))
        battle.assert_called_once()

    def test_RBC039_IntegrationPositive_a_bot_never_merged_before_is_not_held_by_the_daily_rule(self):
        self.later = self.merged_at()
        with patch.object(assess, "ROOT", self.root):
            self.assertIsNone(assess.published_today(self.base, "bots/python/Newcomer"))
            self.assertIsNotNone(assess.published_today(self.base, "bots/python/Lone"))

    def test_RBC039_IntegrationPositive_a_moderator_may_remove_a_bot_on_the_day_it_was_published(self):
        # The daily rule holds a submission, never a moderator pulling the bot that was published today.
        self.later = self.merged_at()
        verdict = self.assess_removal("bots/python/Lone")
        self.assertEqual(("escalate", "Moderator change needs review: removed bots/python/Lone"), (verdict.kind, verdict.reason))

    def test_RBC039_IntegrationNegative_regenerating_the_catalog_never_applies_the_daily_rule(self):
        # The rule lives only in the assessment of a submission; the catalog generator does not know it.
        generator = (assess.ROOT / "scripts" / "validate_bot.py").read_text(encoding="utf-8")
        self.assertNotIn("published_today", generator)
        self.assertNotIn("published version per UTC day", generator)


class ExactCommitDecisionTest(unittest.TestCase):
    def setUp(self):
        self.pr = {"state": "open", "base": {"ref": "main", "sha": "c" * 40}, "head": {"sha": SHA}, "draft": False}

    def test_clean_verdict_approves_and_merges_only_the_tested_sha(self):
        calls = []

        def fake_api(method, path, payload=None):
            calls.append((method, path, payload))
            if path == "pulls/12/merge":
                return {"merged": True}
            return self.pr if path == "pulls/12" else {}

        with patch.object(moderate, "api", side_effect=fake_api):
            moderate.automated(12, SHA, "clean", "battle passed", "https://example.test/run")
        review = next(payload for method, path, payload in calls if path == "pulls/12/reviews")
        merge = next(payload for method, path, payload in calls if path == "pulls/12/merge")
        self.assertEqual(review["event"], "APPROVE")
        self.assertEqual(review["commit_id"], SHA)
        self.assertEqual(merge["sha"], SHA)

    def test_verified_catalog_uses_catalog_status_and_exact_commit_review(self):
        calls = []

        def fake_api(method, path, payload=None):
            calls.append((method, path, payload))
            if path == "pulls/12/merge":
                return {"merged": True}
            return self.pr if path == "pulls/12" else {}

        with patch.object(moderate, "api", side_effect=fake_api):
            moderate.automated(12, SHA, "catalog", "generated files match", "")
        self.assertTrue(any(path == f"statuses/{SHA}" and payload["description"] == "Generated catalog verified"
                            for _, path, payload in calls))
        self.assertTrue(any(path == "pulls/12/reviews" and payload["commit_id"] == SHA
                            for _, path, payload in calls))
        self.assertTrue(any(path == "pulls/12/merge" and payload["sha"] == SHA
                            for _, path, payload in calls))

    def test_new_commit_cannot_receive_a_stale_verdict(self):
        self.pr["head"]["sha"] = "b" * 40
        with patch.object(moderate, "api", return_value=self.pr) as api:
            moderate.automated(12, SHA, "clean", "battle passed", "")
        self.assertEqual(api.call_count, 1)

    def test_changed_base_cannot_receive_a_stale_verdict(self):
        with patch.object(moderate, "api", return_value=self.pr) as api:
            moderate.automated(12, SHA, "clean", "battle passed", "", "d" * 40)
        self.assertFalse(any(call.args[1] == "pulls/12/merge" for call in api.call_args_list))
        self.assertTrue(any(call.args[1] == f"statuses/{SHA}" and call.args[2]["state"] == "pending"
                            for call in api.call_args_list))

    def test_runtime_failure_requests_changes_and_blocks(self):
        calls = []

        def fake_api(method, path, payload=None):
            calls.append((method, path, payload))
            return self.pr if path == "pulls/12" else {}

        with patch.object(moderate, "api", side_effect=fake_api):
            moderate.automated(12, SHA, "reject", "bot timed out", "")
        self.assertTrue(any(path == "pulls/12/reviews" and payload["event"] == "REQUEST_CHANGES"
                            for _, path, payload in calls))
        self.assertFalse(any(path == "pulls/12/merge" for _, path, _ in calls))

    def test_uncertain_result_requires_human_moderators(self):
        calls = []

        def fake_api(method, path, payload=None):
            calls.append((method, path, payload))
            return self.pr if path == "pulls/12" else {}

        with patch.object(moderate, "api", side_effect=fake_api):
            moderate.automated(12, SHA, "escalate", "suspicious network code", "")
        self.assertTrue(any(path == f"statuses/{SHA}" and payload["state"] == "pending"
                            for _, path, payload in calls))
        self.assertTrue(any(path == "issues/12/comments" and moderate.MODERATOR_MENTION in payload["body"]
                            for _, path, payload in calls))
        self.assertFalse(any(path == "pulls/12/merge" for _, path, _ in calls))

    def test_active_team_member_can_clear_a_pending_escalation(self):
        calls = []

        def fake_api(method, path, payload=None):
            calls.append((method, path, payload))
            if path == "pulls/12":
                return self.pr
            if path == "issues/comments/42":
                return {"body": f"/moderation approve {SHA[:12]} Reviewed the extra source", "user": {"login": "reviewer"}}
            if path == f"commits/{SHA}/status":
                return {"statuses": [{"context": moderate.CONTEXT, "state": "pending"}]}
            return {}

        with patch.object(moderate, "api", side_effect=fake_api), patch.object(
            moderate, "active_moderator", return_value=True
        ) as membership:
            moderate.human_override(12, SHA, 42)
        membership.assert_called_once_with("reviewer")
        self.assertTrue(any(path == f"statuses/{SHA}" and payload["state"] == "success"
                            for _, path, payload in calls))
        self.assertFalse(any(path == "pulls/12/merge" for _, path, _ in calls))

    def test_an_approval_of_an_earlier_commit_does_not_approve_a_newer_head(self):
        def fake_api(method, path, payload=None):
            if path == "pulls/12":
                return self.pr
            if path == "issues/comments/42":
                return {"body": "/moderation approve 0123456789ab Reviewed the earlier commit", "user": {"login": "reviewer"}}
            raise AssertionError("No status or merge may be written")

        with patch.object(moderate, "api", side_effect=fake_api), patch.object(moderate, "active_moderator", return_value=True):
            with self.assertRaises(moderate.GitHubError) as raised:
                moderate.human_override(12, SHA, 42)
        self.assertIn("review the new commit", str(raised.exception))

    def test_an_approval_without_the_commit_is_refused(self):
        def fake_api(method, path, payload=None):
            if path == "pulls/12":
                return self.pr
            if path == "issues/comments/42":
                return {"body": "/moderation approve Reviewed the extra source", "user": {"login": "reviewer"}}
            raise AssertionError("No status or merge may be written")

        with patch.object(moderate, "api", side_effect=fake_api), patch.object(moderate, "active_moderator", return_value=True):
            with self.assertRaises(moderate.GitHubError):
                moderate.human_override(12, SHA, 42)

    def test_other_commenter_cannot_clear_an_escalation(self):
        def fake_api(method, path, payload=None):
            if path == "pulls/12":
                return self.pr
            if path == "issues/comments/42":
                return {"body": f"/moderation approve {SHA[:12]} Looks good to me", "user": {"login": "someone-else"}}
            raise AssertionError("No status or merge may be written")

        with patch.object(moderate, "api", side_effect=fake_api), patch.object(
            moderate, "active_moderator", return_value=False
        ) as membership:
            with self.assertRaises(moderate.GitHubError):
                moderate.human_override(12, SHA, 42)
        membership.assert_called_once_with("someone-else")

    def test_team_membership_must_be_active(self):
        for state, expected in (("active", True), ("pending", False)):
            with self.subTest(state=state), patch.object(moderate, "request", return_value={"state": state}) as request:
                self.assertIs(moderate.active_moderator("reviewer"), expected)
                request.assert_called_once_with("GET", "orgs/robocode-dev/teams/rumble-moderators/memberships/reviewer")

    def test_absent_or_unavailable_team_membership_cannot_approve(self):
        with patch.object(moderate, "request", side_effect=moderate.GitHubError("missing", 404)):
            self.assertFalse(moderate.active_moderator("outsider"))
        with patch.object(moderate, "request", return_value=None):
            self.assertFalse(moderate.active_moderator("reviewer"))
        with patch.object(moderate, "request", side_effect=moderate.GitHubError("forbidden", 403)):
            with self.assertRaises(moderate.GitHubError):
                moderate.active_moderator("reviewer")


class CatalogVerificationTest(unittest.TestCase):
    def setUp(self):
        self.pr = {"state": "open", "draft": False, "base": {"ref": "main", "sha": "c" * 40},
                   "head": {"sha": SHA, "ref": "catalog/pr-7-123-1", "repo": {"full_name": "robocode-dev/rumble-bots"}},
                   "user": {"login": verify_catalog.PUBLISHER_LOGIN}}

    def test_other_author_cannot_claim_generated_catalog(self):
        self.pr["user"]["login"] = "untrusted"
        with patch.dict("os.environ", {"GITHUB_REPOSITORY": "robocode-dev/rumble-bots"}), patch.object(
            verify_catalog, "api", return_value=self.pr
        ) as api:
            with self.assertRaisesRegex(verify_catalog.VerificationError, "publisher-created"):
                verify_catalog.verify(12, 7)
        self.assertEqual(api.call_count, 1)

    def test_moved_main_cannot_validate_stale_catalog(self):
        with patch.dict("os.environ", {"GITHUB_REPOSITORY": "robocode-dev/rumble-bots"}), patch.object(
            verify_catalog, "api", return_value=self.pr
        ), patch.object(verify_catalog, "git", return_value="d" * 40):
            with self.assertRaisesRegex(verify_catalog.VerificationError, "Main moved"):
                verify_catalog.verify(12, 7)

    def test_multiple_unpublished_bots_need_ownership_review(self):
        source = {"merged_at": "2026-10-21T00:00:00Z", "base": {"ref": "main"},
                  "user": {"login": "contributor"}}

        def fake_api(method, path, payload=None):
            if path == "pulls/12":
                return self.pr
            if path == "pulls/7":
                return source
            if path.startswith("pulls/7/files"):
                return [{"filename": "bots/python/Nova/Nova.json"}]
            raise AssertionError(path)

        with patch.dict("os.environ", {"GITHUB_REPOSITORY": "robocode-dev/rumble-bots"}), patch.object(
            verify_catalog, "api", side_effect=fake_api
        ), patch.object(verify_catalog, "git", return_value="c" * 40), patch.object(
            verify_catalog, "unpublished_bot_paths", return_value={"bots/python/Nova", "bots/java/Other"}
        ):
            with self.assertRaisesRegex(verify_catalog.VerificationError, "Other unpublished bot changes"):
                verify_catalog.verify(12, 7)

    def test_catalog_must_match_trusted_regeneration(self):
        base = "c" * 40
        generated_at = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        proposed = {"bots/index.json": json.dumps({"generatedAt": generated_at}) + "\n",
                    "bots/owners.json": "{}\n"}
        regenerated = proposed.copy()
        source = {"merged_at": generated_at, "base": {"ref": "main"},
                  "head": {"sha": "d" * 40},
                  "user": {"login": "contributor"}}
        statuses = [{"context": moderate.CONTEXT, "state": "success",
                     "creator": {"login": verify_catalog.APP_LOGIN}}]
        source_matches_main = [True]

        def fake_api(method, path, payload=None):
            if path == "pulls/12":
                return self.pr
            if path == "pulls/7":
                return source
            if path.startswith("pulls/7/files"):
                return [{"filename": "bots/python/Nova/Nova.json"}]
            if path == f"commits/{'d' * 40}/statuses?per_page=100":
                return statuses
            raise AssertionError(path)

        def fake_git(*args):
            if args == ("rev-parse", "HEAD"):
                return base
            if args == ("rev-parse", "refs/remotes/origin/catalog-verify"):
                return SHA
            if args == ("rev-parse", f"{SHA}^"):
                return base
            if args[:2] == ("diff", "--name-only"):
                return "bots/index.json"
            if args[0] == "show":
                return proposed[args[1].split(":", 1)[1]].strip()
            if args[:2] == ("diff", "--quiet"):
                if not source_matches_main[0]:
                    raise CalledProcessError(1, ["git", *args])
                return ""
            raise AssertionError(args)

        with patch.dict("os.environ", {"GITHUB_REPOSITORY": "robocode-dev/rumble-bots"}), patch.object(
            verify_catalog, "api", side_effect=fake_api
        ), patch.object(verify_catalog, "unpublished_bot_paths", return_value={"bots/python/Nova"}), patch.object(
            verify_catalog, "git", side_effect=fake_git), patch.object(
            verify_catalog.subprocess, "run", return_value=CompletedProcess([], 0, "", "")
        ), patch.object(verify_catalog.Path, "read_text", autospec=True, side_effect=lambda path, encoding=None: regenerated[path.as_posix()]):
            self.assertEqual((SHA, base), verify_catalog.verify(12, 7))
            regenerated["bots/owners.json"] = '{"owner": "wrong"}\n'
            with self.assertRaisesRegex(verify_catalog.VerificationError, "Generated content differs"):
                verify_catalog.verify(12, 7)
            regenerated["bots/owners.json"] = proposed["bots/owners.json"]
            source_matches_main[0] = False
            with self.assertRaisesRegex(verify_catalog.VerificationError, "source bot content differs"):
                verify_catalog.verify(12, 7)
            source_matches_main[0] = True
            statuses[0]["creator"] = {"login": "untrusted"}
            with self.assertRaisesRegex(verify_catalog.VerificationError, "no successful moderator App status"):
                verify_catalog.verify(12, 7)
            statuses[0].pop("creator")
            with self.assertRaisesRegex(verify_catalog.VerificationError, "no successful moderator App status"):
                verify_catalog.verify(12, 7)

    def test_moderator_only_source_publishes_without_new_ownership(self):
        base = "c" * 40
        generated_at = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        catalog = {"bots/index.json": json.dumps({"generatedAt": generated_at}) + "\n", "bots/owners.json": "{}\n"}
        source = {"merged_at": generated_at, "base": {"ref": "main"}, "head": {"sha": "d" * 40},
                  "user": {"login": "moderator"}}
        statuses = [{"context": moderate.CONTEXT, "state": "success", "creator": {"login": verify_catalog.APP_LOGIN}}]
        files = [{"filename": "bots/python/Orbit/Orbit.json", "status": "removed"},
                 {"filename": "bots/java/RumbleTestScout/RumbleTestScout.sh", "status": "removed"}]
        existing: set[str] = set()
        pending: set[str] = set()
        compared = []

        def fake_api(method, path, payload=None):
            if path == "pulls/12":
                return self.pr
            if path == "pulls/7":
                return source
            if path.startswith("pulls/7/files"):
                return files
            if path == f"commits/{'d' * 40}/statuses?per_page=100":
                return statuses
            raise AssertionError(path)

        def fake_git(*args):
            if args in (("rev-parse", "HEAD"), ("rev-parse", f"{SHA}^")):
                return base
            if args == ("rev-parse", "refs/remotes/origin/catalog-verify"):
                return SHA
            if args[:2] == ("diff", "--name-only"):
                return "bots/index.json\nbots/owners.json"
            if args[0] == "show":
                return catalog[args[1].split(":", 1)[1]].strip()
            if args[:2] == ("diff", "--quiet"):
                compared.append(args[4:])
                return ""
            raise AssertionError(args)

        with patch.dict("os.environ", {"GITHUB_REPOSITORY": "robocode-dev/rumble-bots"}), patch.object(
            verify_catalog, "api", side_effect=fake_api
        ), patch.object(verify_catalog, "unpublished_bot_paths", side_effect=lambda root: pending), patch.object(
            verify_catalog, "git", side_effect=fake_git), patch.object(
            verify_catalog.subprocess, "run", return_value=CompletedProcess([], 0, "", "")
        ), patch.object(verify_catalog.Path, "exists", autospec=True, side_effect=lambda path: path.as_posix() in existing
        ), patch.object(verify_catalog.Path, "read_text", autospec=True,
                        side_effect=lambda path, encoding=None: catalog[path.as_posix()]):
            self.assertEqual((SHA, base), verify_catalog.verify(12, 7))
            self.assertEqual([("--", "bots/java/RumbleTestScout", "bots/python/Orbit")], compared)

            existing.add("bots/python/Orbit")
            with self.assertRaisesRegex(verify_catalog.VerificationError, "still exists on main"):
                verify_catalog.verify(12, 7)
            existing.clear()

            pending.add("bots/java/Other")
            with self.assertRaisesRegex(verify_catalog.VerificationError, "Other unpublished bot changes"):
                verify_catalog.verify(12, 7)
            pending.clear()

            # A disqualification only edits banned.json; it is published the same way.
            files[:] = [{"filename": "bots/banned.json", "status": "modified"}]
            compared.clear()
            self.assertEqual((SHA, base), verify_catalog.verify(12, 7))
            self.assertEqual([("--", "bots/banned.json")], compared)

            # Deleting banned.json, or renaming a file onto it, is not a moderator change.
            for status in ("removed", "renamed"):
                files[:] = [{"filename": "bots/banned.json", "status": status}]
                with self.assertRaisesRegex(verify_catalog.VerificationError, "exactly one bot directory"):
                    verify_catalog.verify(12, 7)
            files[:] = [{"filename": "bots/banned.json", "status": "modified"}]

            files.append({"filename": "bots/java/Other/Other.json", "status": "added"})
            with self.assertRaisesRegex(verify_catalog.VerificationError, "exactly one bot directory"):
                verify_catalog.verify(12, 7)


if __name__ == "__main__":
    unittest.main()
