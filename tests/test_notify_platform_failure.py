import unittest
from unittest.mock import patch

from moderation.notify_platform_failure import notify
from moderation.recheck_catalog import PlatformFailureCluster, publication_candidate
import test_recheck_catalog as fixtures


class PlatformNoticeTest(unittest.TestCase):
    def diagnostic(self):
        fixture = fixtures.RecheckCatalogTest()
        fixture.setUp()
        twice = ["battle_failed", "battle_failed"]
        with self.assertRaises(PlatformFailureCluster) as blocked:
            publication_candidate(
                fixture.catalog, fixtures.REVISION, fixtures.IMAGE, fixtures.report(fixture.catalog, Left=twice, Right=twice)
            )
        return {"code": "platform_failure_cluster", "image": fixtures.IMAGE, "platforms": blocked.exception.platforms}

    @patch("moderation.notify_platform_failure.api")
    def test_platform_failure_alert_links_to_report_and_mentions_moderators(self, api):
        api.return_value = {"html_url": "https://github.com/robocode-dev/rumble-bots/issues/1"}
        self.assertEqual(notify(self.diagnostic(), "42"), api.return_value["html_url"])
        method, endpoint, payload = api.call_args.args
        self.assertEqual((method, endpoint), ("POST", "issues"))
        self.assertIn("@robocode-dev/rumble-moderators", payload["body"])
        self.assertIn("JVM: 2 of 2 active bots failed twice", payload["body"])
        self.assertIn(fixtures.IMAGE, payload["body"])
        self.assertIn("/actions/runs/42", payload["body"])

    @patch("moderation.notify_platform_failure.api")
    def test_invalid_diagnostic_does_not_open_an_issue(self, api):
        diagnostic = self.diagnostic()
        for overrides in (
            {"code": "reference_check_failed"},
            {"image": "untrusted"},
            {"platforms": {}},
            {"platforms": {"JVM": {"confirmedFailures": 2, "activeIndividuals": 5}}},
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                notify(diagnostic | overrides, "42")
        api.assert_not_called()
