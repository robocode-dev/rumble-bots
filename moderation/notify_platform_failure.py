"""Open a moderator issue when a public recheck blocks a platform-wide hold."""

from __future__ import annotations

import json
import os
import re

from moderation.moderate import MODERATOR_MENTION, api


REPOSITORY = "robocode-dev/rumble-bots"
IMAGE = re.compile(r"ghcr\.io/robocode-dev/rumble-client@sha256:[0-9a-f]{64}")
PLATFORMS = {"JVM", "Python", "C#", "TypeScript"}


def notify(alert: dict, run_id: str) -> str:
    image = alert["image"]
    if alert["code"] != "platform_failure_cluster" or not IMAGE.fullmatch(image):
        raise ValueError("Expected a platform failure diagnostic for a pinned public image.")
    if not re.fullmatch(r"[0-9]+", run_id):
        raise ValueError("Expected a GitHub Actions run ID.")

    details = []
    for platform, counts in sorted(alert["platforms"].items()):
        failed = counts["confirmedFailures"]
        total = counts["activeIndividuals"]
        if (platform not in PLATFORMS or type(failed) is not int or type(total) is not int
                or not 2 <= failed <= total or 2 * failed < total):
            raise ValueError("Invalid platform failure counts.")
        details.append(f"- {platform}: {failed} of {total} active bots failed twice.")
    if not details:
        raise ValueError("The diagnostic contains no affected platforms.")

    body = "\n".join([
        f"{MODERATOR_MENTION} The public catalog recheck blocked automatic availability changes.",
        "", f"Image: `{image}`", "", *details, "",
        f"[Workflow run and report](https://github.com/{REPOSITORY}/actions/runs/{run_id})",
    ])
    issue = api("POST", "issues", {
        "title": "Public Rumble catalog recheck blocked by platform failures",
        "body": body,
    })
    return issue["html_url"]


def main() -> None:
    if os.environ["GITHUB_REPOSITORY"] != REPOSITORY or os.environ["GITHUB_REF"] != "refs/heads/main":
        raise ValueError("Only the public main workflow can notify moderators.")
    print(notify(json.loads(os.environ["ALERT"]), os.environ["GITHUB_RUN_ID"]))


if __name__ == "__main__":
    main()
