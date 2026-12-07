#!/usr/bin/env python3
"""Compare a Java submission with the trusted catalog without running bot code."""

import argparse
import html
import json
import os
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import quote

from assess import ROOT, changed_files, classify_paths


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=ROOT, stderr=subprocess.PIPE)


def stage_java(revision: str, directory: str, destination: Path) -> bool:
    total = 0
    for entry in git("ls-tree", "-rlz", revision, "--", directory + "/").split(b"\0"):
        if not entry:
            continue
        metadata, raw_path = entry.split(b"\t", 1)
        if not raw_path.startswith((directory + "/").encode("utf-8")) or not raw_path.endswith(b".java"):
            continue
        mode, _, oid, size = metadata.split()
        if mode not in (b"100644", b"100755"):
            raise ValueError("Non-regular Java source file")
        total += int(size)
        if total > 2_000_000:
            raise ValueError("Java source exceeds the comparison size limit")
        relative = raw_path.decode("utf-8").removeprefix(directory + "/")
        parts = relative.split("/")
        if any(part in ("", ".", "..") or re.search(r'[\\:*?"<>|\x00-\x1f]', part)
               or part.endswith((".", " ")) or getattr(os.path, "isreserved", lambda _: False)(part)
               for part in parts):
            raise ValueError("Unsupported Java source path")
        target = destination.joinpath(*parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as file:
            file.write(git("cat-file", "blob", oid.decode("ascii")))
    return destination.exists()


def location(revision: str, directory: str, match: dict, side: str) -> str:
    path = match[f"{side.lower()}FileName"].replace("\\", "/").split("/", 1)[1]
    start = match[f"startIn{side}"]["line"]
    end = max(start, match[f"endIn{side}"]["line"])
    url = f"https://github.com/robocode-dev/rumble-bots/blob/{revision}/{quote(directory + '/' + path)}#L{start}-L{end}"
    return f'<a href="{url}">{html.escape(path)}:{start}-{end}</a>'


def summarize(report: Path, base: str, head: str, candidate: str, entries: dict) -> str:
    with zipfile.ZipFile(report) as archive:
        info = json.loads(archive.read("runInformation.json"))
        comparisons = [json.loads(archive.read(name)) for name in archive.namelist()
                       if name.startswith("comparisons/")]
    comparisons.sort(key=lambda result: result["similarities"]["LONGEST_MATCH"], reverse=True)
    if not comparisons:
        raise ValueError("JPlag produced no candidate comparisons")
    lines = [f"Compared `{head}` with {len(comparisons)} active Java catalog entries at `{base}`.",
             f"JPlag skipped {len(info['failedSubmissions'])} source submissions.",
             "Similarity is review evidence. It does not determine authorship or licensing."]
    for result in comparisons[:3]:
        if not result["matches"]:
            continue
        first_is_candidate = result["firstSubmissionId"] == "new_candidate"
        candidate_side, catalog_side = ("First", "Second") if first_is_candidate else ("Second", "First")
        entry = entries[result[f"{catalog_side.lower()}SubmissionId"]]
        name = html.escape(f"{entry['name']} {entry['version']}")
        match = max(result["matches"], key=lambda item: item["lengthOfFirst"])
        submitted = location(head, candidate, match, candidate_side)
        existing = location(base, entry["path"], match, catalog_side)
        lines.append(f"- {name} has a longest match of {match['lengthOfFirst']} tokens "
                     f"({submitted} and {existing}).")
    return "\n\n".join(lines)


def compare(base: str, head: str, jar: Path) -> str:
    candidate, _ = classify_paths(changed_files(base, head))
    if not candidate or not candidate.startswith("bots/java/"):
        return "Skipped. This trial covers pull requests that change one Java bot directory."
    catalog = json.loads(git("show", f"{base}:bots/index.json"))
    with tempfile.TemporaryDirectory(prefix="rumble-jplag-") as work:
        root = Path(work)
        if not stage_java(head, candidate, root / "new" / "candidate"):
            return "Skipped. The Java bot directory contains no source at the reviewed revision."
        entries = {}
        for entry in catalog["bots"]:
            directory = entry["path"]
            if (not directory.startswith("bots/java/") or directory == candidate
                    or entry["status"] != "active" or entry.get("teamMembers")):
                continue
            identifier = f"bot{len(entries)}"
            if stage_java(base, directory, root / "old" / identifier):
                entries[f"old_{identifier}"] = entry
        if not entries:
            return "Skipped. The base catalog contains no other active Java bots with source."
        starter = root / "starter"
        if not stage_java(base, "templates/java/StarterBot", starter):
            raise ValueError("Trusted Java starter source is missing")
        report = root / "report.jplag"
        subprocess.run(
            ["java", "-Xmx1g", "-jar", str(jar.resolve()), "--mode", "RUN", "--cluster-skip",
             "--normalize", "--language", "java", "--min-tokens", "15", "--shown-comparisons", "-1",
             "--base-code", str(starter), "--new", str(root / "new"), "--old", str(root / "old"),
             "--result-file", str(report)],
            cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90, check=True,
        )
        return summarize(report, base, head, candidate, entries)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--jar", type=Path, required=True)
    args = parser.parse_args()
    if not all(re.fullmatch(r"[a-f0-9]{40}", revision) for revision in (args.base, args.head)):
        parser.error("base and head must be full commit SHAs")
    summary = "## JPlag similarity report\n\n"
    try:
        summary += compare(args.base, args.head, args.jar)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, zipfile.BadZipFile) as error:
        summary += f"Comparison unavailable for this revision ({type(error).__name__})."
        raise SystemExit(summary)
    finally:
        if summary_path := os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(summary_path, "a", encoding="utf-8") as file:
                file.write(summary + "\n")
    if not summary_path:
        print(summary)


if __name__ == "__main__":
    main()
