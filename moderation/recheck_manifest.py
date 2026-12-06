#!/usr/bin/env python3
"""Prepare a read-only manifest for a catalog-wide Rumble startup check."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from scripts.validate_bot import is_current


ROOT = Path(__file__).resolve().parents[1]
COMMIT = re.compile(r"[0-9a-f]{40}")
SOURCE_HASH = re.compile(r"sha256:[0-9a-f]{64}")
IMAGE = re.compile(r"(?:ghcr\.io/robocode-dev/rumble-client@)?sha256:[0-9a-f]{64}")
BOT_DIRECTORY = re.compile(r"bots/(?:java|csharp|python|typescript)/[^/\\\x00-\x1f]+")
INACTIVE = ("retired", "superseded", "disqualified", "inactive")


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", *args], cwd=root, encoding="utf-8", stderr=subprocess.PIPE,
    )


def active_entries(catalog: dict[str, Any], *, include_inactive: bool = False) -> list[dict[str, Any]]:
    entries = catalog.get("bots")
    if not isinstance(entries, list):
        raise ValueError("The catalog must list its bot entries.")

    active = []
    identities: set[tuple[str, str]] = set()
    paths: set[str] = set()
    fields = ("name", "version", "platform", "path", "sourceHash", "owner")
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("The catalog contains an invalid bot entry.")
        status = entry.get("status")
        if status in INACTIVE and not (include_inactive and is_current(entry)):
            continue
        if not is_current(entry) or any(
            not isinstance(entry.get(field), str) or not entry[field].strip() for field in fields
        ):
            raise ValueError("The catalog contains an invalid active entry or unknown status.")
        path = entry["path"]
        if not BOT_DIRECTORY.fullmatch(path) or path.rsplit("/", 1)[1] in (".", ".."):
            raise ValueError("An active bot has an invalid source directory.")
        if not SOURCE_HASH.fullmatch(entry["sourceHash"]):
            raise ValueError("An active bot has an invalid source hash.")
        members = entry.get("teamMembers", [])
        if not isinstance(members, list) or not all(
            isinstance(member, str) and member.strip() for member in members
        ):
            raise ValueError("An active bot has invalid team members.")
        identity = (entry["name"], entry["version"])
        if identity in identities or path in paths:
            raise ValueError("The catalog contains duplicate active versions or source directories.")
        identities.add(identity)
        paths.add(path)
        active.append({field: entry[field] for field in fields} | {"teamMembers": members})

    return sorted(active, key=lambda entry: (entry["name"], entry["version"]))


def read_catalog(root: Path, catalog_commit: str) -> dict[str, Any]:
    if not COMMIT.fullmatch(catalog_commit):
        raise ValueError("Provide the full Git commit of the published catalog.")
    if git(root, "cat-file", "-t", catalog_commit).strip() != "commit":
        raise ValueError("The catalog revision must be a Git commit.")
    catalog = json.loads(git(root, "show", f"{catalog_commit}:bots/index.json"))
    if not isinstance(catalog, dict) or type(catalog.get("schemaVersion")) is not int or catalog["schemaVersion"] != 1:
        raise ValueError("The catalog must use schema version 1.")
    return catalog


def build_manifest(
    root: Path, catalog_commit: str, image: str, *, include_inactive: bool = False,
) -> dict[str, Any]:
    if not IMAGE.fullmatch(image):
        raise ValueError("Provide the Rumble client image pinned by its SHA-256 digest.")
    catalog = read_catalog(root, catalog_commit)
    source_commit = catalog.get("commit")
    if not isinstance(source_commit, str) or not COMMIT.fullmatch(source_commit):
        raise ValueError("The catalog has no complete source commit.")
    if git(root, "cat-file", "-t", source_commit).strip() != "commit":
        raise ValueError("The bot source revision must be a Git commit.")

    bots = active_entries(catalog, include_inactive=include_inactive)
    if bots:
        paths = {entry["path"] for entry in bots}
        objects = git(root, "--literal-pathspecs", "ls-tree", "-z", "--full-tree", source_commit, "--", *sorted(paths))
        source_paths = set()
        for item in objects.split("\0"):
            if item:
                metadata, path = item.split("\t", 1)
                if metadata.split()[1] == "tree":
                    source_paths.add(path)
        if source_paths != paths:
            raise ValueError("An active bot directory is missing from the catalog's source commit.")

    return {
        "schemaVersion": 1,
        "catalogCommit": catalog_commit,
        "sourceCommit": source_commit,
        "image": image,
        "bots": bots,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog-commit", required=True)
    parser.add_argument("--image", required=True)
    args = parser.parse_args()
    try:
        manifest = build_manifest(ROOT, args.catalog_commit, args.image)
    except subprocess.CalledProcessError:
        print("The pinned Git snapshot or catalog file is unavailable.", file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
