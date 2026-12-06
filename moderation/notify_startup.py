"""Notify owners once a directly failed bot version has a published startup hold."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import tempfile
from pathlib import Path
from time import monotonic

from moderation.recheck_catalog import identity
from moderation.recheck_manifest import COMMIT, IMAGE, SOURCE_HASH
from scripts.validate_bot import STARTUP_FAILURE


def api(repo: str, path: str, payload: dict | None = None, *, pages: bool = False, raw: bool = False,
        timeout: float = 60):
    command = ["gh", "api", f"repos/{repo}/{path}"]
    if pages:
        command.extend(["--paginate", "--slurp"])
    if raw:
        command.extend(["-H", "Accept: application/vnd.github.raw+json"])
    if payload is not None:
        command.extend(["--method", "POST", "--input", "-"])
    result = subprocess.run(command, input=json.dumps(payload) if payload is not None else None,
                            capture_output=True, encoding="utf-8", check=True, timeout=timeout)
    return json.loads(result.stdout)


def marker(key: tuple[str, str], test_id: str = "") -> str:
    digest = hashlib.sha256(json.dumps(key, ensure_ascii=False).encode("utf-8")).hexdigest()
    if test_id:
        return f"<!-- rumble-startup-hold-test:{test_id}:{digest} -->"
    return f"<!-- rumble-startup-hold:{digest} -->"


def held_failures(catalog: dict, report: dict, *, test: bool = False) -> list[tuple[dict, dict]]:
    if bool(report.get("testRun")) != test:
        return []
    entries = {
        identity(entry): entry for entry in catalog["bots"]
        if entry.get("status") == "inactive" and entry.get("inactiveReason") == STARTUP_FAILURE
    }
    return [
        (entry, result)
        for result in report["results"]
        if (entry := entries.get(identity(result))) is not None
        and (not test or entry["name"] == "Orbit")
        and SOURCE_HASH.fullmatch(str(result.get("sourceHash", "")))
        and result["sourceHash"] == entry.get("sourceHash")
        and result.get("attempts") == ["battle_failed", "battle_failed"]
    ]


def earlier_passes(repo: str, keys: set[tuple[str, str]], before_run: int) -> tuple[dict, bool]:
    passes = {}
    deadline = monotonic() + 120

    def time_left() -> float:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("Previous passing reports lookup ran out of time.")
        return min(60, remaining)

    try:
        pages = api(repo, "actions/workflows/recheck-catalog.yml/runs?branch=main&status=completed&per_page=100",
                    pages=True, timeout=time_left())
        runs = sorted((run["id"] for page in pages for run in page["workflow_runs"]), reverse=True)
        for run in runs:
            if not keys:
                break
            if run >= before_run:
                continue
            artifacts = api(repo, f"actions/runs/{run}/artifacts", timeout=time_left())["artifacts"]
            reports = [item for item in artifacts
                       if not item["expired"] and re.fullmatch(r"public-recheck-report-[0-9]+", item["name"])]
            if not reports:
                continue
            artifact = max(reports, key=lambda item: int(item["name"].rsplit("-", 1)[1]))
            with tempfile.TemporaryDirectory(prefix="rumble-pass-") as directory:
                subprocess.run(["gh", "run", "download", str(run), "--repo", repo,
                                "--name", artifact["name"], "--dir", directory],
                               capture_output=True, check=True, timeout=time_left())
                report = json.loads((Path(directory) / "public-recheck.json").read_bytes())
            if report.get("testRun") or not IMAGE.fullmatch(report.get("image", "")):
                continue
            passed = {identity(result) for result in report["results"] if result["outcome"] == "passed"}
            for key in passed & keys:
                passes[key] = (report, f"https://github.com/{repo}/actions/runs/{run}/artifacts/{artifact['id']}")
            keys -= passed
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print("Previous passing reports are temporarily unavailable.")
        return passes, False
    return passes, True


def describe_image(report: dict, url: str) -> str:
    if not IMAGE.fullmatch(report.get("image", "")):
        raise ValueError("The recheck report has no pinned image.")
    details = report.get("imageDetails") or {}
    versions = ", ".join(
        f"{name} {details[name]}" for name in ("Client", "Java", "Python", ".NET", "Node")
        if re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,5}){0,3}(?:-SNAPSHOT)?", str(details.get(name, "")))
    ) or "runtime versions unavailable"
    return f"`{report['image']}` ([{versions}]({url}))"


def issue(entry: dict, result: dict, report: dict, report_url: str, last_pass: tuple[dict, str] | None,
          teams: list[str], *, history_available: bool = True, test_id: str = "") -> dict:
    key = identity(entry)
    name, version = key
    if not re.fullmatch(r"[A-Za-z0-9-]{1,39}", entry["owner"]):
        raise ValueError("The catalog owner is not a GitHub login.")
    if not COMMIT.fullmatch(report.get("catalogCommit", "")):
        raise ValueError("The recheck report has no pinned catalog revision.")
    image = describe_image(report, report_url)
    previous = "No earlier passing image report is available."
    if last_pass:
        previous = describe_image(*last_pass)
    elif not history_available:
        previous = "The lookup for earlier passing image reports is temporarily unavailable."
    if not report["image"].startswith("ghcr.io/robocode-dev/rumble-client@") or not IMAGE.fullmatch(report["image"]):
        raise ValueError("A public owner notice needs a published client image.")
    setup = (
        f"docker pull {report['image']}\n"
        "git clone https://github.com/robocode-dev/rumble-bots-test.git .rumble-recheck-tools\n"
        "git -C .rumble-recheck-tools checkout cc2387f4bb11967487f9f741faf6a35f2fa95355"
    )
    reproduction_note = "Run these commands from a clone of the public bot repository to repeat the startup check."
    reproduce = (
        "import json, sys; from pathlib import Path; from moderation.recheck import recheck; "
        "print(json.dumps(recheck(Path('..'), *sys.argv[1:]), indent=2))"
    )
    command = (
        f"(cd .rumble-recheck-tools && python -c {shlex.quote(reproduce)} {report['catalogCommit']} "
        f"{report['image']} {shlex.quote(f'{name} {version}')})"
    )
    trace = result.get("startupTrace", [])
    trace = [line for line in trace if re.fullmatch(r"[A-Za-z0-9_.-]{1,100}:[0-9]{1,7}|[A-Za-z]{3,48}(?:Error|Exception)", line)]
    excerpt = ("\n\n```text\n" + "\n".join(trace[:100]) + "\n```") if trace else " No bot stack trace was available."
    evidence = "Startup evidence."
    if trace and (attempt := result.get("startupTraceAttempt")) in (1, 2):
        evidence = f"Startup evidence from attempt {attempt}."
    remainder = f"\n\n[Download the full sanitized trace]({report_url})." if len(trace) > 100 else ""
    team_note = f"\n\nAffected teams {', '.join(teams)}." if teams else ""
    title = f"Rumble startup hold for {name} {version}"
    test_note = ""
    if test_id:
        title = f"[Test] {title} ({test_id})"
        test_note = "\n\nThis controlled test intentionally stops Orbit from starting. No owner action is needed."
        reproduction_note = "The commands below check the normal image. The test image deliberately changed the launcher."
    return {
        "title": title,
        "body": (
            f"@{entry['owner']} **{name} {version}** failed both startup attempts and is temporarily inactive."
            f"{test_note}{team_note}\n\n"
            f"- Tested image and runtime versions {image}\n"
            f"- Last known passing image and runtime versions {previous}\n"
            f"- Failure code `battle_failed`\n\n"
            f"{reproduction_note}\n\n"
            f"```sh\n{setup}\n{command}\n```\n\n"
            f"{evidence}{excerpt}{remainder}\n\n{marker(key, test_id)}"
        ),
    }


def notify(repo: str, catalog: dict, report: dict, run: int, artifact: int, *, test_id: str = "", actor: str = "") -> None:
    pending = held_failures(catalog, report, test=bool(test_id))
    if test_id and (len(pending) != 1 or pending[0][0]["owner"].casefold() != actor.casefold()):
        raise ValueError("The test requires Orbit's verified hold and its owner as the dispatch operator.")
    if not pending:
        return
    notices = api(repo, "issues?state=all&creator=github-actions%5Bbot%5D&per_page=100", pages=True)
    bodies = [item.get("body") or "" for page in notices for item in page
              if "pull_request" not in item and item.get("user", {}).get("login") == "github-actions[bot]"]
    pending = [(entry, result) for entry, result in pending
               if not any(marker(identity(entry), test_id) in body for body in bodies)]
    if not pending:
        if test_id:
            print("The owner notice for this test ID already exists.")
        return
    previous, history_available = earlier_passes(repo, {identity(entry) for entry, _ in pending}, run)
    url = f"https://github.com/{repo}/actions/runs/{run}/artifacts/{artifact}"
    for _, result in pending:
        current = api(repo, "contents/bots/index.json?ref=main", raw=True)
        still_held = held_failures(current, report | {"results": [result]}, test=bool(test_id))
        if test_id and (len(still_held) != 1 or still_held[0][0]["owner"].casefold() != actor.casefold()):
            raise ValueError("Orbit's hold or owner changed during the notice test.")
        if not still_held:
            continue
        [(entry, _)] = still_held
        member = " ".join(identity(entry))
        teams = [" ".join(identity(team)) for team in current["bots"]
                 if team.get("status") == "inactive" and team.get("inactiveReason") == "inactive_member"
                 and member in team.get("teamMembers", [])]
        payload = issue(entry, result, report, url, previous.get(identity(entry)), teams,
                        history_available=history_available, test_id=test_id)
        created = api(repo, "issues", payload)
        print(f"Opened startup hold notice #{created['number']}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--artifact", type=int, required=True)
    args = parser.parse_args()
    repository = os.environ["GITHUB_REPOSITORY"]
    if repository != "robocode-dev/rumble-bots":
        parser.error("Owner notices are enabled only in the public Rumble.")
    notify(repository, json.loads(args.catalog.read_bytes()), json.loads(args.report.read_bytes()),
           int(os.environ["GITHUB_RUN_ID"]), args.artifact)
