"""Fixture checks for reversible availability without catalog publication."""

import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from moderation.recheck_catalog import PlatformFailureCluster, catalog_candidate, main, publication_candidate
from moderation.recheck_manifest import active_entries
from scripts.validate_bot import Bot, INACTIVE_MEMBER, STARTUP_FAILURE, generated_catalog


REVISION = "a" * 40
SOURCE = "b" * 40
IMAGE = "ghcr.io/robocode-dev/rumble-client@sha256:" + "c" * 64
HASH = "sha256:" + "d" * 64


def bot(name: str, *, status: str = "active", members: tuple[str, ...] = ()) -> dict:
    return {
        "name": name, "version": "1.0.0", "platform": "JVM", "path": f"bots/java/{name}",
        "sourceHash": HASH, "owner": "original-owner", "authors": ["Author"], "addedAt": "2026-01-01",
        "status": status, "teamMembers": list(members),
    }


def report(catalog: dict, **overrides: list[str]) -> dict:
    return {
        "schemaVersion": 1, "catalogCommit": REVISION, "sourceCommit": SOURCE, "image": IMAGE,
        "referenceOutcome": "passed", "teamReferenceOutcome": "passed",
        "results": [
            {"name": entry["name"], "version": entry["version"], "platform": entry["platform"],
             "outcome": attempts[-1], "attempts": attempts}
            for entry in active_entries(catalog, include_inactive=True)
            for attempts in [overrides.get(entry["name"], ["passed"])]
        ],
    }


class RecheckCatalogTest(unittest.TestCase):
    def setUp(self) -> None:
        self.catalog = {
            "schemaVersion": 1, "commit": SOURCE, "generatedAt": "2026-01-01T00:00:00Z",
            "bots": [
                bot("Left"), bot("Right"), bot("Pair", members=("Left 1.0.0", "Right 1.0.0")),
                bot("Retired", status="retired"), bot("Banned", status="disqualified"),
            ],
        }

    def testRBC051_IntegrationPositive_publication_holds_and_restores_the_same_versions(self) -> None:
        confirmed = ["battle_failed", "battle_failed"]
        inactive = publication_candidate(self.catalog, REVISION, IMAGE, report(self.catalog, Left=confirmed))
        left, right, pair, retired, banned = inactive["bots"]
        active_left, active_right, active_pair, *history = self.catalog["bots"]
        self.assertEqual(left, active_left | {"status": "inactive", "inactiveReason": STARTUP_FAILURE})
        self.assertEqual(pair, active_pair | {"status": "inactive", "inactiveReason": INACTIVE_MEMBER})
        self.assertEqual([right, retired, banned], [active_right, *history])
        self.assertEqual(inactive["commit"], self.catalog["commit"])
        self.assertEqual(publication_candidate(inactive, REVISION, IMAGE, report(inactive)), self.catalog)
        self.assertEqual(publication_candidate(self.catalog, REVISION, IMAGE, report(self.catalog)), self.catalog)

    def testRBC051_IntegrationNegative_incomplete_or_stale_reports_cannot_be_published(self) -> None:
        incomplete = report(self.catalog, Left=["infrastructure_error"])
        with self.assertRaisesRegex(ValueError, "completed battle verdict"):
            publication_candidate(self.catalog, REVISION, IMAGE, incomplete)
        stale = report(self.catalog) | {"catalogCommit": "d" * 40}
        with self.assertRaisesRegex(ValueError, "pinned catalog"):
            publication_candidate(self.catalog, REVISION, IMAGE, stale)
        empty = self.catalog | {"bots": []}
        with self.assertRaisesRegex(ValueError, "completed battle verdict"):
            publication_candidate(empty, REVISION, IMAGE, report(empty))

    def testRBC051_IntegrationNegative_a_platform_safeguard_prevents_publication(self) -> None:
        twice = ["battle_failed", "battle_failed"]
        with self.assertRaises(PlatformFailureCluster):
            publication_candidate(self.catalog, REVISION, IMAGE, report(self.catalog, Left=twice, Right=twice))

    def testRBC046_IntegrationPositive_confirmed_failure_and_recovery_carry_availability_through_teams(self) -> None:
        twice = ["battle_failed", "battle_failed"]
        inactive = catalog_candidate(self.catalog, REVISION, IMAGE, report(self.catalog, Left=twice, Pair=twice))
        left, right, pair, retired, banned = inactive["bots"]
        self.assertEqual((left["status"], left["inactiveReason"]), ("inactive", STARTUP_FAILURE))
        self.assertEqual((pair["status"], pair["inactiveReason"]), ("inactive", INACTIVE_MEMBER))
        self.assertEqual([entry["name"] for entry in active_entries(inactive)], ["Right"])
        self.assertEqual([entry["name"] for entry in active_entries(inactive, include_inactive=True)],
                         ["Left", "Pair", "Right"])
        self.assertEqual([right, retired, banned], [self.catalog["bots"][i] for i in (1, 3, 4)])
        self.assertEqual(left["owner"], "original-owner")
        incomplete = catalog_candidate(inactive, REVISION, IMAGE, report(inactive, Pair=["infrastructure_error"]))
        self.assertEqual(incomplete["bots"][0], self.catalog["bots"][0])
        self.assertEqual(incomplete["bots"][2], pair)
        recovered = catalog_candidate(incomplete, REVISION, IMAGE, report(incomplete))
        self.assertEqual(recovered, self.catalog)

    def testRBC046_IntegrationPositive_regeneration_keeps_the_hold_for_same_or_replacement_version(self) -> None:
        inactive = catalog_candidate(self.catalog, REVISION, IMAGE,
                                     report(self.catalog, Left=["battle_failed", "battle_failed"]))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "bots").mkdir()
            (root / "bots/banned.json").write_text("{}", encoding="utf-8")
            (root / "bots/index.json").write_text(json.dumps(inactive), encoding="utf-8")
            owners = {"owners": [{"ownerId": "original-owner", "accounts": ["original-owner"], "bots": ["Left"]}]}
            (root / "bots/owners.json").write_text(json.dumps(owners), encoding="utf-8")
            for version in ("1.0.0", "1.0.1"):
                with self.subTest(version=version):
                    source = Bot(root / "bots/java/Left", "java",
                                 {"name": "Left", "version": version, "authors": ["Author"]}, HASH)
                    regenerated, _ = generated_catalog([source], root, "publisher")
                    current, = active_entries(regenerated, include_inactive=True)
                    self.assertEqual((current["version"], current["owner"]), (version, "original-owner"))
                    self.assertEqual(active_entries(regenerated), [])
                    left = [entry for entry in regenerated["bots"] if entry["name"] == "Left"]
                    self.assertEqual(len(left), 1 if version == "1.0.0" else 2)
                    if version == "1.0.1":
                        self.assertEqual(left[0]["status"], "superseded")
                        regenerated["commit"] = SOURCE
                        recovered = catalog_candidate(regenerated, REVISION, IMAGE, report(regenerated))
                        self.assertEqual([entry["version"] for entry in active_entries(recovered)], ["1.0.1"])

    def testRBC046_IntegrationNegative_infrastructure_errors_do_not_clear_a_direct_hold(self) -> None:
        inactive = catalog_candidate(self.catalog, REVISION, IMAGE,
                                     report(self.catalog, Left=["battle_failed", "battle_failed"]))
        failed = report(inactive, Left=["battle_failed", "infrastructure_error"], Pair=["infrastructure_error"])
        self.assertEqual(catalog_candidate(inactive, REVISION, IMAGE, failed), inactive)

    def testRBC046_IntegrationNegative_incompatible_and_incomplete_verdicts_are_refused(self) -> None:
        for field, value in (("catalogCommit", "f" * 40), ("sourceCommit", "f" * 40), ("image", "sha256:" + "f" * 64)):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "pinned"):
                catalog_candidate(self.catalog, REVISION, IMAGE, report(self.catalog) | {field: value})
        partial = report(self.catalog)
        partial["results"].pop()
        with self.assertRaisesRegex(ValueError, "every current"):
            catalog_candidate(self.catalog, REVISION, IMAGE, partial)
        with self.assertRaisesRegex(ValueError, "contradictory"):
            catalog_candidate(self.catalog, REVISION, IMAGE, report(self.catalog, Left=["battle_failed"]))

    def testRBC046_IntegrationNegative_a_skipped_entry_blocks_the_candidate(self) -> None:
        for outcome in ("source_hash_mismatch", "team_member_unavailable", "team_roster_mismatch"):
            with self.subTest(outcome=outcome):
                skipped = report(self.catalog, Left=["battle_failed", "battle_failed"])
                pair = next(entry for entry in skipped["results"] if entry["name"] == "Pair")
                pair.update(outcome=outcome, attempts=[])
                with self.assertRaisesRegex(ValueError, "skipped entries"):
                    catalog_candidate(self.catalog, REVISION, IMAGE, skipped)

    def testRBC049_IntegrationPositive_failed_references_emit_an_alert_without_a_candidate(self) -> None:
        for names, field, check, outcome in (
            (("Left", "Right"), "referenceOutcome", "individual", "battle_failed"),
            (("Pair",), "teamReferenceOutcome", "TwinDuel", "infrastructure_error"),
        ):
            with self.subTest(check=check):
                failed = report(self.catalog)
                failed[field] = outcome
                for entry in failed["results"]:
                    if entry["name"] in names:
                        entry.update(outcome="reference_check_failed", attempts=[])
                args = ["recheck_catalog", "--catalog-commit", REVISION, "--image", IMAGE, "--report", "report.json"]
                stdout, stderr = StringIO(), StringIO()
                with (
                    patch("sys.argv", args),
                    patch("moderation.recheck_catalog.read_catalog", return_value=self.catalog),
                    patch.object(Path, "read_text", return_value=json.dumps(failed)),
                    redirect_stdout(stdout),
                    redirect_stderr(stderr),
                ):
                    self.assertEqual(main(), 4)
                self.assertEqual(stdout.getvalue(), "")
                alert = json.loads(stderr.getvalue())
                self.assertEqual((alert["code"], alert["image"], alert["checks"]),
                                 ("reference_check_failed", IMAGE, {check: outcome}))

    def testRBC047_IntegrationPositive_a_new_or_unknown_image_with_half_a_platform_failing_is_blocked(self) -> None:
        catalog = self.catalog | {"bots": [*self.catalog["bots"], bot("Third"), bot("Fourth")]}
        before = json.dumps(catalog)
        twice = ["battle_failed", "battle_failed"]
        failures = report(catalog, Left=twice, Right=twice, Pair=twice)
        for previous in (None, "sha256:" + "e" * 64):
            with self.subTest(previous=previous), self.assertRaises(PlatformFailureCluster) as blocked:
                catalog_candidate(catalog, REVISION, IMAGE, failures, previous_image=previous)
            self.assertEqual(blocked.exception.platforms, {"JVM": {"confirmedFailures": 2, "activeIndividuals": 4}})
            self.assertEqual(json.dumps(catalog), before)

    def testRBC047_IntegrationNegative_teams_inactive_entries_and_infrastructure_do_not_count(self) -> None:
        inactive = bot("Held", status="inactive") | {"inactiveReason": STARTUP_FAILURE}
        catalog = self.catalog | {"bots": [*self.catalog["bots"], inactive]}
        twice = ["battle_failed", "battle_failed"]
        failures = report(catalog, Left=twice, Right=["battle_failed", "infrastructure_error"], Pair=twice, Held=twice)
        candidate = catalog_candidate(catalog, REVISION, IMAGE, failures)
        self.assertEqual([entry["name"] for entry in active_entries(candidate)], ["Right"])

    def testRBC047_IntegrationNegative_same_image_or_less_than_half_does_not_block(self) -> None:
        twice = ["battle_failed", "battle_failed"]
        catalog = self.catalog | {"bots": [*self.catalog["bots"], bot("Third"), bot("Fourth"), bot("Fifth")]}
        failures = report(catalog, Left=twice, Right=twice)
        candidate = catalog_candidate(catalog, REVISION, IMAGE, failures, previous_image="sha256:" + "f" * 64)
        self.assertEqual([entry["name"] for entry in active_entries(candidate)], ["Fifth", "Fourth", "Third"])

        same_image = IMAGE.rsplit("@", 1)[-1]
        candidate = catalog_candidate(
            self.catalog, REVISION, IMAGE, report(self.catalog, Left=twice, Right=twice), previous_image=same_image,
        )
        self.assertEqual(active_entries(candidate), [])
        with self.assertRaisesRegex(ValueError, "previous image must be pinned"):
            catalog_candidate(self.catalog, REVISION, IMAGE, report(self.catalog), previous_image="latest")
