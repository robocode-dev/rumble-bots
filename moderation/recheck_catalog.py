#!/usr/bin/env python3
"""Prepare a catalog candidate from a trusted, complete startup recheck report."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from moderation.recheck_manifest import COMMIT, IMAGE, ROOT, active_entries, read_catalog
from scripts.validate_bot import STARTUP_FAILURE, is_current, project_availability


SKIPPED = {"reference_check_failed", "source_hash_mismatch", "team_member_unavailable", "team_roster_mismatch"}
REFERENCE_FAILURES = ("reference_missing", "source_hash_mismatch", "battle_failed", "infrastructure_error")
MIN_PLATFORM_FAILURES = 2


class ReferenceCheckFailed(ValueError):
    """A control battle did not establish that the image can run the checks."""

    def __init__(self, checks: dict[str, str]) -> None:
        super().__init__("The recheck could not verify its reference battles.")
        self.checks = checks


class PlatformFailureCluster(ValueError):
    """A rechecked image may have broken a platform."""

    def __init__(self, platforms: dict[str, dict[str, int]]) -> None:
        super().__init__("Review the image before changing the catalog. Multiple active bots on a platform failed startup.")
        self.platforms = platforms


def identity(entry: dict[str, Any]) -> tuple[str, str]:
    return entry["name"], entry["version"]


def checked_outcomes(
    catalog: dict[str, Any], catalog_commit: str, image: str, report: dict[str, Any],
) -> dict[tuple[str, str], str]:
    if (type(report.get("schemaVersion")) is not int or report["schemaVersion"] != 1
            or not COMMIT.fullmatch(catalog_commit) or report.get("catalogCommit") != catalog_commit
            or not COMMIT.fullmatch(str(catalog.get("commit"))) or report.get("sourceCommit") != catalog["commit"]
            or not IMAGE.fullmatch(image) or report.get("image") != image):
        raise ValueError("The recheck report does not match the pinned catalog, source and image.")

    expected = {identity(entry): entry for entry in active_entries(catalog, include_inactive=True)}
    results = report.get("results")
    if not isinstance(results, list):
        raise ValueError("The recheck report must list its results.")
    outcomes = {}
    for result in results:
        if not isinstance(result, dict) or not all(isinstance(result.get(key), str) for key in ("name", "version", "outcome")):
            raise ValueError("The recheck report contains a malformed result.")
        key = identity(result)
        if key not in expected or key in outcomes or result.get("platform") != expected[key]["platform"]:
            raise ValueError("The recheck report contains an unexpected or duplicate entry.")
        outcome = result["outcome"]
        attempts = result.get("attempts")
        reference = report.get("teamReferenceOutcome" if expected[key]["teamMembers"] else "referenceOutcome")
        if attempts != [] or outcome not in SKIPPED:
            valid_attempts = (
                outcome in ("passed", "infrastructure_error")
                and attempts in ([outcome], ["battle_failed", outcome])
                or outcome == "battle_failed" and attempts == ["battle_failed", "battle_failed"]
            )
            if not valid_attempts or reference != "passed":
                raise ValueError("The recheck report contains a contradictory battle verdict.")
        elif outcome == "reference_check_failed" and reference == "passed":
            raise ValueError("The recheck report contradicts the reference result.")
        outcomes[key] = outcome
    if outcomes.keys() != expected.keys():
        raise ValueError("The recheck report must cover every current bot and team.")
    return outcomes


def catalog_candidate(
    catalog: dict[str, Any], catalog_commit: str, image: str, report: dict[str, Any], *,
    previous_image: str | None = None,
) -> dict[str, Any]:
    outcomes = checked_outcomes(catalog, catalog_commit, image, report)
    references = {
        "individual": report.get("referenceOutcome"),
        "TwinDuel": report.get("teamReferenceOutcome"),
    }
    if any(result not in ("passed", "not_needed", *REFERENCE_FAILURES) for result in references.values()):
        raise ValueError("The recheck report contains an invalid reference outcome.")
    failures = {name: result for name, result in references.items() if result in REFERENCE_FAILURES}
    if failures:
        raise ReferenceCheckFailed(failures)
    if SKIPPED.intersection(outcomes.values()):
        raise ValueError("The recheck report contains skipped entries and cannot produce a catalog candidate.")

    if previous_image is not None and not IMAGE.fullmatch(previous_image):
        raise ValueError("The previous image must be pinned by its SHA-256 digest.")
    if previous_image is None or previous_image.rsplit("@", 1)[-1] != image.rsplit("@", 1)[-1]:
        total: Counter[str] = Counter()
        failed: Counter[str] = Counter()
        for entry in catalog["bots"]:
            if entry["status"] == "active" and not entry.get("teamMembers"):
                platform = entry["platform"]
                total[platform] += 1
                if outcomes[identity(entry)] == "battle_failed":
                    failed[platform] += 1
        affected = {
            platform: {"confirmedFailures": failed[platform], "activeIndividuals": total[platform]}
            for platform in sorted(failed)
            if failed[platform] >= MIN_PLATFORM_FAILURES and 2 * failed[platform] >= total[platform]
        }
        if affected:
            raise PlatformFailureCluster(affected)

    entries = [dict(entry) for entry in catalog["bots"]]
    for entry in entries:
        if not is_current(entry):
            continue
        outcome = outcomes[identity(entry)]
        if outcome == "passed" and entry.get("status") == "inactive":
            entry["status"] = "active"
            entry.pop("inactiveReason")
        elif outcome == "battle_failed" and not entry.get("teamMembers"):
            entry.update(status="inactive", inactiveReason=STARTUP_FAILURE)

    # A member's confirmed failure can explain a team's failure in the same run.
    eligible_members = {
        f"{entry['name']} {entry['version']}" for entry in entries
        if entry.get("status") == "active" and not entry.get("teamMembers")
    }
    for entry in entries:
        members = entry.get("teamMembers", [])
        if (is_current(entry) and members and all(member in eligible_members for member in members)
                and outcomes[identity(entry)] == "battle_failed"):
            entry.update(status="inactive", inactiveReason=STARTUP_FAILURE)
    return catalog | {"bots": project_availability(entries)}


def publication_candidate(
    catalog: dict[str, Any], catalog_commit: str, image: str, report: dict[str, Any], *,
    previous_image: str | None = None,
) -> dict[str, Any]:
    candidate = catalog_candidate(catalog, catalog_commit, image, report, previous_image=previous_image)
    if not report["results"] or any(
        result["outcome"] not in ("passed", "battle_failed") for result in report["results"]
    ):
        raise ValueError("Catalog publication needs a completed battle verdict for every current entry.")
    return candidate


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog-commit", required=True, help="Expected current catalog commit")
    parser.add_argument("--image", required=True, help="Expected image pinned by digest")
    parser.add_argument("--previous-image", help="Digest of the previously accepted image, if known")
    parser.add_argument("--report", type=Path, required=True, help="Complete report from the trusted recheck")
    parser.add_argument("--for-publication", action="store_true", help="Require a battle verdict for every entry")
    args = parser.parse_args()
    try:
        original = read_catalog(ROOT, args.catalog_commit)
        report = json.loads(args.report.read_text(encoding="utf-8-sig"))
        if not isinstance(report, dict):
            raise ValueError("The recheck report must be a JSON object.")
        prepare = publication_candidate if args.for_publication else catalog_candidate
        candidate = prepare(original, args.catalog_commit, args.image, report, previous_image=args.previous_image)
    except PlatformFailureCluster as error:
        print(json.dumps({
            "code": "platform_failure_cluster", "message": str(error), "image": args.image,
            "previousImage": args.previous_image, "platforms": error.platforms,
        }), file=sys.stderr)
        return 3
    except ReferenceCheckFailed as error:
        print(json.dumps({
            "code": "reference_check_failed", "message": str(error), "image": args.image,
            "checks": error.checks,
        }), file=sys.stderr)
        return 4
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Catalog candidate refused: {error}", file=sys.stderr)
        return 1
    print(json.dumps(candidate, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
