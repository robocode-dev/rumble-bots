import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from moderation.notify_startup import earlier_passes, held_failures, issue, marker, notify
from moderation.startup_diagnostics import startup_trace


REPO = "robocode-dev/rumble-bots"
SOURCE = "c" * 40
HASH = "sha256:" + "b" * 64
ARTIFACT = "https://github.com/robocode-dev/rumble-bots/actions/runs/50/artifacts/60"
IMAGE = "ghcr.io/robocode-dev/rumble-client@sha256:" + "a" * 64


class NotifyStartupTest(unittest.TestCase):
    def setUp(self):
        self.entry = {"name": "Orbit", "version": "1.0.0", "owner": "example-owner", "status": "inactive",
                      "inactiveReason": "startup_failure", "sourceHash": HASH}
        self.team = {"name": "OrbitVector", "version": "2.0.0", "owner": "other-owner", "status": "inactive",
                     "inactiveReason": "inactive_member", "teamMembers": ["Orbit 1.0.0", "Vector 1.0.0"]}
        self.catalog = {"commit": SOURCE, "bots": [self.entry, self.team]}
        self.result = {"name": "Orbit", "version": "1.0.0", "sourceHash": HASH,
                       "attempts": ["battle_failed", "battle_failed"],
                       "startupTrace": ["Orbit.py:42", "ValueError"], "startupTraceAttempt": 1}
        self.report = {"sourceCommit": SOURCE, "catalogCommit": "d" * 40, "image": IMAGE,
                       "imageDetails": {"Client": "0.6.0-SNAPSHOT", "Python": "3.14.2"}, "results": [self.result]}

    def testRBC052_IntegrationPositive_one_issue_for_the_published_hold_includes_diagnostics_and_history(self):
        previous = (self.report | {"imageDetails": {"Python": "3.14.1"}}, "https://example.invalid/earlier")
        with patch("moderation.notify_startup.api", side_effect=[[], self.catalog, {"number": 123}]) as remote:
            with patch("moderation.notify_startup.earlier_passes", return_value=({("Orbit", "1.0.0"): previous}, True)):
                notify(REPO, self.catalog, self.report, 50, 60)
        payload = remote.call_args.args[2]
        for expected in ("@example-owner", "OrbitVector 2.0.0", "Python 3.14.2", "Python 3.14.1",
                         "battle_failed", "attempt 1", "Orbit.py:42", "'Orbit 1.0.0'", ARTIFACT):
            self.assertIn(expected, payload["body"])
        self.assertNotIn("@other-owner", payload["body"])

    def testRBC052_IntegrationNegative_closed_owner_notice_blocks_repeat(self):
        closed = {"state": "closed", "body": marker(("Orbit", "1.0.0")), "user": {"login": "github-actions[bot]"}}
        with patch("moderation.notify_startup.api", return_value=[[closed]]) as remote:
            notify(REPO, self.catalog, self.report, 50, 60)
        remote.assert_called_once()

    def testRBC052_IntegrationPositive_opt_in_test_notice_deduplicates_without_consuming_the_real_notice(self):
        test = self.report | {"testRun": True}
        key = ("Orbit", "1.0.0")
        real = {"body": marker(key), "user": {"login": "github-actions[bot]"}}
        with patch("moderation.notify_startup.api", side_effect=[[[real]], self.catalog, {"number": 123}]) as remote:
            with patch("moderation.notify_startup.earlier_passes", return_value=({}, True)):
                notify(REPO, self.catalog, test, 50, 60, test_id="owner-check", actor="example-owner")
        notice = remote.call_args.args[2]
        self.assertIn("[Test]", notice["title"])
        self.assertIn(marker(key, "owner-check"), notice["body"])
        self.assertNotIn(marker(key), notice["body"])
        with patch("moderation.notify_startup.api", return_value=[[
            notice | {"state": "closed", "user": {"login": "github-actions[bot]"}},
        ]]) as remote:
            notify(REPO, self.catalog, test, 51, 61, test_id="owner-check", actor="example-owner")
        remote.assert_called_once()

    def testRBC052_IntegrationNegative_opt_in_test_refuses_other_dispatch_actors(self):
        with patch("moderation.notify_startup.api") as remote:
            with self.assertRaisesRegex(ValueError, "owner as the dispatch operator"):
                notify(REPO, self.catalog, self.report | {"testRun": True}, 50, 60,
                       test_id="owner-check", actor="other-owner")
        remote.assert_not_called()

    def testRBC052_IntegrationNegative_unpublished_test_and_dependency_failures_do_not_notify(self):
        self.assertEqual(held_failures(self.catalog, self.report | {"testRun": True}), [])
        self.assertEqual(held_failures(self.catalog, self.report | {"results": [
            self.result | {"sourceHash": "sha256:" + "e" * 64},
        ]}), [])
        self.assertEqual(held_failures(self.catalog, self.report | {"results": [
            self.result | {"sourceHash": None},
        ]}), [])
        result = self.result | {"name": self.team["name"], "version": self.team["version"]}
        self.assertEqual(held_failures(self.catalog, self.report | {"results": [result]}), [])
        self.assertEqual(held_failures(self.catalog, self.report | {"results": [self.result | {"attempts": ["battle_failed"]}]}), [])

    def testRBC052_IntegrationNegative_recovery_during_history_lookup_blocks_issue_creation(self):
        current = self.catalog | {"bots": [self.entry | {"status": "active"}, self.team]}
        with patch("moderation.notify_startup.api", side_effect=[[], current]) as remote:
            with patch("moderation.notify_startup.earlier_passes", return_value=({}, True)):
                notify(REPO, self.catalog, self.report, 50, 60)
        self.assertEqual(remote.call_count, 2)

    def testRBC052_IntegrationPositive_unrelated_submissions_keep_the_same_hold_notifiable(self):
        catalog = self.catalog | {"commit": "e" * 40}
        current = catalog | {"commit": "f" * 40}
        with patch("moderation.notify_startup.api", side_effect=[[], current, {"number": 123}]) as remote:
            with patch("moderation.notify_startup.earlier_passes", return_value=({}, True)):
                notify(REPO, catalog, self.report, 50, 60)
        self.assertEqual(remote.call_count, 3)
        self.assertIn("@example-owner", remote.call_args.args[2]["body"])

    def test_public_notice_rejects_an_image_that_owners_cannot_pull(self):
        local = self.report | {"image": "sha256:" + "a" * 64}
        with self.assertRaisesRegex(ValueError, "published client image"):
            issue(self.entry, self.result, local, ARTIFACT, None, [])

    def testRBC052_IntegrationPositive_prior_image_search_skips_test_and_failed_reports(self):
        found = {"image": IMAGE, "imageDetails": {"Python": "3.14.2"}, "results": [
            {"name": "Orbit", "version": "1.0.0", "outcome": "passed"},
        ]}
        report_for_run = {"49": found | {"testRun": True}, "48": found | {
            "results": [{"name": "Orbit", "version": "1.0.0", "outcome": "battle_failed"}],
        }, "47": found}

        def download(args, **_):
            (Path(args[-1]) / "public-recheck.json").write_text(json.dumps(report_for_run[args[3]]), encoding="utf-8")

        runs = [{"workflow_runs": [{"id": number} for number in (50, 49, 48, 47)]}]
        artifacts = [{"artifacts": [{"id": number, "name": "public-recheck-report-1", "expired": False}]}
                     for number in (80, 81, 82)]
        with patch("moderation.notify_startup.api", side_effect=[runs, *artifacts]):
            with patch("moderation.notify_startup.subprocess.run", side_effect=download):
                result = earlier_passes(REPO, {("Orbit", "1.0.0")}, 50)
        self.assertEqual(result, ({("Orbit", "1.0.0"): (found, f"https://github.com/{REPO}/actions/runs/47/artifacts/82")}, True))

    def testRBC052_IntegrationPositive_retained_pass_without_versions_is_linked(self):
        found = {"image": IMAGE, "results": [{"name": "Orbit", "version": "1.0.0", "outcome": "passed"}]}

        def download(args, **_):
            (Path(args[-1]) / "public-recheck.json").write_text(json.dumps(found), encoding="utf-8")

        runs = [{"workflow_runs": [{"id": 49}]}]
        artifacts = {"artifacts": [{"id": 80, "name": "public-recheck-report-1", "expired": False}]}
        with patch("moderation.notify_startup.api", side_effect=[runs, artifacts]):
            with patch("moderation.notify_startup.subprocess.run", side_effect=download):
                previous, available = earlier_passes(REPO, {("Orbit", "1.0.0")}, 50)
        self.assertTrue(available)
        body = issue(self.entry, self.result, self.report, ARTIFACT, previous[("Orbit", "1.0.0")], [])["body"]
        self.assertIn(f"`{IMAGE}` ([runtime versions unavailable](https://github.com/{REPO}/actions/runs/49/artifacts/80))", body)

    def testRBC052_IntegrationPositive_history_lookup_timeout_does_not_prevent_owner_notice(self):
        timeout = subprocess.TimeoutExpired("gh api", 60)
        with patch("moderation.notify_startup.api", side_effect=[[], timeout, self.catalog, {"number": 123}]) as remote:
            notify(REPO, self.catalog, self.report, 50, 60)
        self.assertEqual(remote.call_count, 4)
        self.assertIn("lookup for earlier passing image reports is temporarily unavailable", remote.call_args.args[2]["body"])
        self.assertIn("Orbit.py:42", remote.call_args.args[2]["body"])

    def testRBC052_IntegrationNegative_history_lookup_stops_when_its_time_budget_expires(self):
        runs = [{"workflow_runs": [{"id": 49}]}]
        with patch("moderation.notify_startup.monotonic", side_effect=[0, 0, 120]):
            with patch("moderation.notify_startup.api", return_value=runs) as remote:
                self.assertEqual(earlier_passes(REPO, {("Orbit", "1.0.0")}, 50), ({}, False))
        remote.assert_called_once()

    def testRBC052_IntegrationNegative_trace_drops_messages_paths_and_unrelated_frames(self):
        stderr = """
INFO: [BOOTER] ERROR: File "/tmp/private/bot/Orbit.py", line 42, in start
INFO: [BOOTER] ERROR:   api_key = 'secret-value'
INFO: [BOOTER] ERROR: ValueError: token xyz123 A secret
INFO: [BOOTER] ERROR: File "/tmp/reference/Fire.py", line 10, in run
Exception in thread "main" java.lang.IllegalStateException: internal paths
"""
        self.assertEqual(startup_trace(stderr, {"Orbit.py"}), ("Orbit.py:42", "ValueError"))
        trace = [f"Orbit.py:{i}" for i in range(1, 103)] + ["@everyone"]
        body = issue(self.entry, self.result | {"startupTrace": trace}, self.report, ARTIFACT, None, [])["body"]
        self.assertIn("Orbit.py:100", body)
        self.assertNotIn("Orbit.py:101", body)
        self.assertNotIn("@everyone", body)
        self.assertIn("Download the full sanitized trace", body)

    def testRBC052_IntegrationPositive_dotnet_argument_exception_retains_type_and_source_line(self):
        stderr = """
INFO: [BOOTER] ERROR: Unhandled exception. System.ArgumentException: private configuration value
INFO: [BOOTER] ERROR:    at Scout.Main() in /tmp/private/Scout.cs:line 14
"""
        self.assertEqual(startup_trace(stderr, {"Scout.cs"}), ("ArgumentException", "Scout.cs:14"))
