#!/usr/bin/env python3
"""Validate Rumble bot submissions and generate their catalog using only the Python standard library."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import unicodedata
from urllib.parse import unquote
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

ALLOWED_LICENSES = {"MIT", "Apache-2.0", "BSD-3-Clause", "GPL-3.0-or-later"}
PLATFORMS = {
    "csharp": (".cs", "C#", "Robocode.TankRoyale.BotApi"),
    "java": (".java", "JVM", "dev.robocode.tankroyale.botapi"),
    "python": (".py", "Python", "robocode_tank_royale"),
    "typescript": (".ts", "TypeScript", "@robocode.dev/tank-royale-bot-api"),
}
FORBIDDEN_SUFFIXES = {".dll", ".exe", ".jar", ".so", ".dylib", ".pyc", ".class", ".zip", ".tar", ".gz"}
# The default number of active entries an owner may have; an owner record may set its own `slotLimit`.
DEFAULT_SLOT_LIMIT = 5
# Files the source scan reads as text besides each platform's source files: other code and the launchers themselves.
SCANNED_TEXT_SUFFIXES = {".java", ".kt", ".cs", ".py", ".pyw", ".ts", ".js", ".mjs", ".cjs", ".tsx", ".jsx", ".sh", ".cmd", ".bat", ".ps1"}
FORBIDDEN_TOKENS = ("processbuilder", "runtime.exec", "subprocess", "os.system", "child_process", "system.diagnostics.process", "socket", "ctypes", "dllimport", "eval(")
TYPESCRIPT_API = "@robocode.dev/tank-royale-bot-api"
# Teams play only this game type; an individual bot must declare it to be a team member.
TEAM_GAME_TYPE = "twinduel"
# The game types the Rumble ranks. Names are matched exactly, so a typo would leave a bot in no ranking.
RANKED_GAME_TYPES = ("1v1", "melee", TEAM_GAME_TYPE)
# The official API's NodeRuntimeAdapter requires its declared `ws` runtime peer.
# Review this boundary against the published API manifest when its dependency set changes.
TYPESCRIPT_RUNTIME_PEERS = {"ws"}
# A C# bot is built by `dotnet run` on every contributor's computer, and building can run code: a NuGet package's build
# files, a project's own targets and commands, and the files below that change how a project is built or restored. So,
# as for TypeScript, only the official API may be referenced, and the project holds only settings and source globs.
CSHARP_API = "Robocode.TankRoyale.BotApi"
CSHARP_PROPERTIES = {
    "OutputType", "TargetFramework", "ImplicitUsings", "Nullable", "UseAppHost", "EnableDefaultCompileItems",
    "RootNamespace", "AssemblyName", "LangVersion", "RollForward", "TreatWarningsAsErrors", "WarningLevel", "Optimize",
}
CSHARP_BUILD_FILE_NAMES = {"global.json", "nuget.config", "directory.packages.props"}
CSHARP_BUILD_FILE_SUFFIXES = {".props", ".targets", ".rsp"}
LEET = str.maketrans({"0": "o", "1": "l", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b", "9": "g", "@": "a", "$": "s", "!": "i", "|": "l"})


class ValidationError(Exception):
    """An actionable submission validation failure."""


@dataclass(frozen=True)
class Bot:
    directory: Path
    platform_key: str
    config: dict[str, Any]
    source_hash: str
    team_members: tuple["Bot", ...] = ()

    @property
    def name(self) -> str:
        return str(self.config["name"])

    @property
    def display_name(self) -> str:
        return f"{self.name} {self.config['version']}"

    @property
    def platform(self) -> str:
        if self.team_members:
            platforms = sorted({member.platform for member in self.team_members})
            return platforms[0] if len(platforms) == 1 else "Mixed"
        return PLATFORMS[self.platform_key][1]

    @property
    def game_types(self) -> list[str] | None:
        """Return the ranked game types this entry plays, or None when an individual bot declares none (any)."""
        if self.team_member_identities:
            return [TEAM_GAME_TYPE]
        value = self.config.get("gameTypes")
        return list(value) if isinstance(value, list) else None

    @property
    def team_member_identities(self) -> list[str]:
        value = self.config.get("teamMembers", [])
        return list(value) if isinstance(value, list) else []


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValidationError(f"{path}: invalid JSON: {error}") from error
    if not isinstance(value, dict):
        raise ValidationError(f"{path}: expected a JSON object")
    return value


def skeleton(name: str) -> str:
    normalized = unicodedata.normalize("NFKD", name).casefold().translate(LEET)
    return "".join(character for character in normalized if character.isalnum())


def tree_hash(directory: Path) -> str:
    digest = hashlib.sha256()
    candidates = (candidate for candidate in directory.rglob("*") if candidate.is_file() and "__pycache__" not in candidate.parts)
    # Path.__lt__ is platform-dependent (case-insensitive on Windows, case-sensitive on POSIX),
    # so sort by an explicit posix-relative-path string to keep this hash stable across platforms.
    for path in sorted(candidates, key=lambda candidate: candidate.relative_to(directory).as_posix()):
        digest.update(path.relative_to(directory).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return f"sha256:{digest.hexdigest()}"


def bot_directories(root: Path) -> list[tuple[str, Path]]:
    bots_root = root / "bots"
    result: list[tuple[str, Path]] = []
    for platform_dir in sorted(path for path in bots_root.iterdir() if path.is_dir()):
        if platform_dir.name not in PLATFORMS:
            raise ValidationError(f"{platform_dir}: unsupported platform directory")
        result.extend((platform_dir.name, path) for path in sorted(platform_dir.iterdir()) if path.is_dir())
    return result


def check_line_endings(directory: Path) -> None:
    """Reject Windows line endings: the catalog holds Unix line endings, and a launcher script with CRLF cannot run under sh."""
    for path in sorted(directory.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        data = path.read_bytes()
        if b"\0" not in data and b"\r\n" in data:
            relative = path.relative_to(directory).as_posix()
            raise ValidationError(f"{directory}: {relative} has Windows line endings (CRLF); convert it to Unix line endings (LF)")


def reject_links(directory: Path) -> None:
    """Reject symbolic links, so the hash and the scans read only what the bot's own directory holds."""
    if directory.is_symlink():
        raise ValidationError(f"{directory}: a bot directory must not be a symbolic link")
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            raise ValidationError(f"{directory}: {path.relative_to(directory).as_posix()} is a symbolic link, which is not allowed")


def validate_bot(platform_key: str, directory: Path, *, smoke: bool) -> Bot:
    source_extension, expected_platform, api_token = PLATFORMS[platform_key]
    reject_links(directory)
    config = read_json(directory / f"{directory.name}.json")
    for field in ("name", "version", "authors", "license"):
        if not config.get(field):
            raise ValidationError(f"{directory}: missing required `{field}` in {directory.name}.json")
    if config["name"] != directory.name:
        raise ValidationError(f"{directory}: directory name must equal config name `{config['name']}`")
    if not isinstance(config["authors"], list) or not all(isinstance(author, str) and author for author in config["authors"]):
        raise ValidationError(f"{directory}: `authors` must be a non-empty list of display names")
    if config["license"] not in ALLOWED_LICENSES:
        raise ValidationError(f"{directory}: `license` must be one of {', '.join(sorted(ALLOWED_LICENSES))}")
    check_line_endings(directory)
    if "teamMembers" in config:
        members = config["teamMembers"]
        if not isinstance(members, list) or len(members) != 2 or not all(isinstance(member, str) and member for member in members):
            raise ValidationError(f"{directory}: `teamMembers` must contain exactly two `<name> <version>` member identities")
        extra = sorted(path.relative_to(directory).as_posix() for path in directory.rglob("*") if path.name != f"{directory.name}.json")
        if extra:
            raise ValidationError(f"{directory}: a team directory must contain only {directory.name}.json, found {', '.join(extra)}")
        if config.get("gameTypes", [TEAM_GAME_TYPE]) != [TEAM_GAME_TYPE]:
            raise ValidationError(f"{directory}: a team plays only `{TEAM_GAME_TYPE}`; omit `gameTypes` or set it to [\"{TEAM_GAME_TYPE}\"]")
        return Bot(directory, platform_key, config, tree_hash(directory))
    game_types = config.get("gameTypes")
    if game_types is not None and (not isinstance(game_types, list) or not game_types
                                   or not all(game_type in RANKED_GAME_TYPES for game_type in game_types)
                                   or len(set(game_types)) != len(game_types)):
        raise ValidationError(f"{directory}: `gameTypes` must be a non-empty list of distinct Rumble game types: "
                              f"{', '.join(RANKED_GAME_TYPES)}")
    if not config.get("platform"):
        raise ValidationError(f"{directory}: missing required `platform` in {directory.name}.json")
    if config["platform"] != expected_platform:
        raise ValidationError(f"{directory}: `{platform_key}` entries require platform `{expected_platform}`")
    if platform_key == "typescript":
        validate_typescript_dependencies(directory)
    if platform_key == "csharp":
        validate_csharp_project(directory)
    for suffix in (".sh", ".cmd"):
        script = directory / f"{directory.name}{suffix}"
        if not script.is_file():
            raise ValidationError(f"{directory}: missing required {directory.name}{suffix} boot script")
        # The smoke check below runs `sh script.sh` directly, which does not need the executable
        # bit, but Tank Royale's real booter execs the script itself and requires it.
        if suffix == ".sh" and not os.access(script, os.X_OK):
            raise ValidationError(f"{directory}: {directory.name}.sh must be committed with the executable bit set")
    source_files = list(directory.rglob(f"*{source_extension}"))
    if not source_files:
        raise ValidationError(f"{directory}: no {source_extension} source file found")
    source_text = "\n".join(path.read_text(encoding="utf-8") for path in source_files).lower()
    if api_token.lower() not in source_text:
        raise ValidationError(f"{directory}: source must reference the official Tank Royale {expected_platform} Bot API")
    for path in directory.rglob("*"):
        if path.is_dir() and path.name in {"node_modules", ".venv", "bin", "obj"}:
            raise ValidationError(f"{path}: generated dependency and build directories are not allowed")
        if not path.is_file():
            continue
        if "__pycache__" in path.parts:
            continue
        if path.suffix.lower() in FORBIDDEN_SUFFIXES:
            raise ValidationError(f"{path}: binary and archive artifacts are not allowed")
    # Every code file and the launchers are scanned, not only the platform's own source files, so a helper in another
    # language or a launcher cannot hide a restricted construct.
    scanned = [path for path in directory.rglob("*")
               if path.is_file() and "__pycache__" not in path.parts and path.suffix.lower() in SCANNED_TEXT_SUFFIXES]
    scanned_text = "\n".join(path.read_text(encoding="utf-8", errors="replace") for path in scanned).lower()
    for token in FORBIDDEN_TOKENS:
        if token in scanned_text:
            raise ValidationError(f"{directory}: source contains restricted construct `{token}` for moderator review")
    bot = Bot(directory, platform_key, config, tree_hash(directory))
    if smoke:
        smoke_bot(bot)
    return bot


def validate_csharp_project(directory: Path) -> None:
    """Check that the C# project only sets build settings, compiles its own source and references the official API."""
    for path in directory.rglob("*"):
        if not path.is_file():
            continue
        name = path.name.lower()
        if name in CSHARP_BUILD_FILE_NAMES or name.startswith("directory.build.") or path.suffix.lower() in CSHARP_BUILD_FILE_SUFFIXES:
            raise ValidationError(f"{path}: this file changes how the bot is built or restored, which is not allowed")
    projects = sorted(path.relative_to(directory).as_posix() for path in directory.rglob("*.csproj"))
    if projects != [f"{directory.name}.csproj"]:
        raise ValidationError(f"{directory}: a C# bot has exactly one project, {directory.name}.csproj, found {', '.join(projects) or 'none'}")
    project_file = directory / f"{directory.name}.csproj"
    text = project_file.read_text(encoding="utf-8")
    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise ValidationError(f"{project_file}: a document type or entity declaration is not allowed")
    try:
        project = ElementTree.fromstring(text)
    except ElementTree.ParseError as error:
        raise ValidationError(f"{project_file}: not a readable project file: {error}") from error
    if project.tag != "Project" or project.attrib != {"Sdk": "Microsoft.NET.Sdk"}:
        raise ValidationError(f"{project_file}: the project must be `<Project Sdk=\"Microsoft.NET.Sdk\">` with no other attributes")
    references = 0
    for group in project:
        if group.tag not in ("PropertyGroup", "ItemGroup"):
            raise ValidationError(f"{project_file}: `{group.tag}` is not allowed; a bot project holds only settings, its source and the official API")
        if group.attrib:
            raise ValidationError(f"{project_file}: `{group.tag}` may not have attributes such as conditions")
        if group.tag == "PropertyGroup":
            for setting in group:
                if setting.tag not in CSHARP_PROPERTIES or setting.attrib or len(setting):
                    raise ValidationError(f"{project_file}: the setting `{setting.tag}` is not allowed; allowed are {', '.join(sorted(CSHARP_PROPERTIES))}")
        elif group.tag == "ItemGroup":
            for item in group:
                if item.tag == "Compile" and set(item.attrib) == {"Include"} and not len(item):
                    include = item.attrib["Include"]
                    if include.startswith(("/", "\\")) or ":" in include or ".." in re.split(r"[\\/]", include):
                        raise ValidationError(f"{project_file}: `Compile` may only include source inside the bot folder")
                elif item.tag == "PackageReference" and item.attrib.get("Include") == CSHARP_API and set(item.attrib) == {"Include", "Version"} and not len(item):
                    if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?", item.attrib["Version"]):
                        raise ValidationError(f"{project_file}: `{CSHARP_API}` must use one exact version")
                    references += 1
                elif item.tag == "PackageReference":
                    raise ValidationError(f"{project_file}: unrelated C# package `{item.attrib.get('Include', '')}` is not allowed; only `{CSHARP_API}` with an exact version is")
                else:
                    raise ValidationError(f"{project_file}: the item `{item.tag}` is not allowed; only `Compile` and the `{CSHARP_API}` package are")
        else:
            raise ValidationError(f"{project_file}: `{group.tag}` is not allowed; a bot project holds only settings, its source and the official API")
    if references != 1:
        raise ValidationError(f"{project_file}: the project must reference `{CSHARP_API}` exactly once")


def validate_typescript_dependencies(directory: Path) -> None:
    """Check reviewable npm declarations without installing or running package code."""
    package = read_json(directory / "package.json")
    allowed = {TYPESCRIPT_API} | TYPESCRIPT_RUNTIME_PEERS
    for section in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
        dependencies = package.get(section, {})
        if not isinstance(dependencies, dict):
            raise ValidationError(f"{directory}: package.json `{section}` must be an object")
        for name, version in dependencies.items():
            if name not in allowed:
                raise ValidationError(f"{directory}: unrelated TypeScript dependency `{name}` is not allowed")
            if not isinstance(version, str) or any(token in version for token in (":", "/", "\\")):
                raise ValidationError(f"{directory}: `{name}` must use a registry version, not a path, URL or package alias")
    dependencies = package.get("dependencies", {})
    if TYPESCRIPT_API not in dependencies:
        raise ValidationError(f"{directory}: package.json dependencies must declare `{TYPESCRIPT_API}`")
    lock = read_json(directory / "package-lock.json")
    packages = lock.get("packages")
    if not isinstance(packages, dict) or not isinstance(packages.get(""), dict):
        raise ValidationError(f"{directory}: package-lock.json must contain npm package metadata")
    for section in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies"):
        if packages[""].get(section, {}) != package.get(section, {}):
            raise ValidationError(f"{directory}: package-lock.json {section} do not match package.json; regenerate the lockfile")
    api = packages.get(f"node_modules/{TYPESCRIPT_API}", {})
    peers = api.get("peerDependencies", {}) if isinstance(api, dict) else {}
    if not isinstance(peers, dict):
        raise ValidationError(f"{directory}: the official API's locked peerDependencies must be an object")
    for peer in TYPESCRIPT_RUNTIME_PEERS:
        if peer not in peers or peer not in dependencies or f"node_modules/{peer}" not in packages:
            raise ValidationError(f"{directory}: the official TypeScript API requires its declared `{peer}` runtime peer in the manifest and lockfile")
    for path in packages:
        if not path:
            continue
        name = path.rsplit("node_modules/", 1)[-1]
        if name not in allowed:
            raise ValidationError(f"{directory}: unrelated locked TypeScript dependency `{name}` is not allowed")
        entry = packages[path]
        if not isinstance(entry, dict) or not isinstance(entry.get("resolved"), str):
            raise ValidationError(f"{directory}: locked `{name}` is missing registry resolution metadata")
        version = entry.get("version")
        if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?", version):
            raise ValidationError(f"{directory}: locked `{name}` must identify a concrete registry version")
        expected_url = f"https://registry.npmjs.org/{name}/-/{name.rsplit('/', 1)[-1]}-{version}.tgz"
        if unquote(entry["resolved"]) != expected_url or not isinstance(entry.get("integrity"), str) or not entry["integrity"]:
            raise ValidationError(f"{directory}: locked `{name}` must resolve to its official npm registry package with integrity metadata")


def resolve_teams(bots: list[Bot]) -> list[Bot]:
    """Bind every team to its member bots, which may live under any platform directory."""
    by_name: dict[str, Bot] = {}
    for bot in bots:
        duplicate = by_name.get(bot.name)
        if duplicate is not None:
            raise ValidationError(f"{bot.directory}: bot name `{bot.name}` is already used by {duplicate.directory}")
        by_name[bot.name] = bot
    by_identity = {bot.display_name: bot for bot in bots}
    resolved: list[Bot] = []
    for bot in bots:
        if not bot.team_member_identities:
            resolved.append(bot)
            continue
        members: list[Bot] = []
        for identity in bot.team_member_identities:
            member = by_identity.get(identity)
            if member is None:
                raise ValidationError(f"{bot.directory}: unknown team member `{identity}`")
            if member.team_member_identities:
                raise ValidationError(f"{bot.directory}: team member `{identity}` cannot be another team")
            if member.game_types is not None and TEAM_GAME_TYPE not in member.game_types:
                raise ValidationError(f"{bot.directory}: team member `{identity}` does not declare the `{TEAM_GAME_TYPE}` game type")
            members.append(member)
        resolved.append(replace(bot, team_members=tuple(members)))
    return resolved


def smoke_bot(bot: Bot) -> None:
    script = bot.directory / f"{bot.name}.sh"
    python_executable = str(Path(sys.executable))
    if os.name == "nt":
        python_executable = "/" + python_executable[0].lower() + python_executable[2:].replace("\\", "/")
    environment = os.environ | {"RUMBLE_PYTHON": python_executable, "RUMBLE_SMOKE": "1"}
    try:
        # The launcher runs in a group of its own, so a timeout stops it with every process it started.
        process = subprocess.Popen(["sh", str(script)], cwd=bot.directory, env=environment, text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=os.name != "nt")
    except OSError as error:
        raise ValidationError(f"{bot.directory}: cannot start source-run smoke check: {error}") from error
    try:
        stdout, stderr = process.communicate(timeout=SMOKE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        stop_group(process)
        raise ValidationError(f"{bot.directory}: source-run smoke check did not report ready within {SMOKE_TIMEOUT_SECONDS} seconds")
    completed = subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)
    if completed.returncode != 0 or f"RUMBLE_SMOKE_READY {bot.name}" not in completed.stdout:
        raise ValidationError(f"{bot.directory}: source-run smoke check failed: {completed.stderr.strip() or completed.stdout.strip()}")


SMOKE_TIMEOUT_SECONDS = 20


def stop_group(process: subprocess.Popen) -> None:
    """Stop a launcher and every process it started, then collect it so no pipe is left open."""
    try:
        if os.name != "nt":
            os.killpg(process.pid, 9)
        else:
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=False)
    except (OSError, ProcessLookupError):
        pass
    try:
        process.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()


def version_key(version: str) -> tuple[int, ...] | None:
    """The numeric parts of a dotted version such as 1.0 or 1.0.0, padded to three, or None for any other form."""
    parts = version.split(".")
    if not 1 <= len(parts) <= 4 or not all(part.isdigit() for part in parts):
        return None
    numbers = [int(part) for part in parts]
    return tuple(numbers + [0] * (3 - len(numbers)))


def disqualified_bot_names(banned: dict[str, Any]) -> set[str]:
    return {entry["bot"] for entry in banned.get("disqualifiedBots", [])}


def excluded_bot_names(bots: list[Bot], disqualified: set[str]) -> set[str]:
    """Return the bots kept out of the active catalog: disqualified bots and teams with a disqualified member."""
    return {bot.name for bot in bots
            if bot.name in disqualified or any(member.name in disqualified for member in bot.team_members)}


STARTUP_FAILURE = "startup_failure"
INACTIVE_MEMBER = "inactive_member"


def is_current(entry: dict[str, Any]) -> bool:
    return entry.get("status") == "active" or (
        entry.get("status") == "inactive" and entry.get("inactiveReason") in (STARTUP_FAILURE, INACTIVE_MEMBER)
    )


def project_availability(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    eligible_members = {
        f"{entry['name']} {entry['version']}" for entry in entries
        if is_current(entry) and not entry.get("teamMembers") and entry.get("inactiveReason") != STARTUP_FAILURE
    }
    result = []
    for entry in entries:
        if not is_current(entry):
            result.append(entry)
            continue
        if entry.get("inactiveReason") == STARTUP_FAILURE:
            result.append(entry | {"status": "inactive"})
        elif entry.get("inactiveReason") == INACTIVE_MEMBER or any(
            member not in eligible_members for member in entry.get("teamMembers", [])
        ):
            result.append(entry | {"status": "inactive", "inactiveReason": INACTIVE_MEMBER})
        else:
            active = entry | {"status": "active"}
            active.pop("inactiveReason", None)
            result.append(active)
    return result


def unpublished_bots(bots: list[Bot], catalog_entries: list[dict[str, Any]]) -> list[Bot]:
    """Return the bots in the tree that differ from their catalog state, which makes them submissions.

    A bot with no active entry that is identical to a disqualified entry is not submitted again:
    it is still disqualified, or it was reinstated unchanged by removing it from banned.json.
    """
    active = {entry["name"]: entry for entry in catalog_entries if is_current(entry)}
    disqualified = {(entry.get("name"), entry.get("version"), entry.get("sourceHash"))
                    for entry in catalog_entries if entry.get("status") == "disqualified"}
    unpublished = []
    for bot in bots:
        entry = active.get(bot.name)
        if entry is None:
            if (bot.name, bot.config["version"], bot.source_hash) not in disqualified:
                unpublished.append(bot)
        elif entry.get("version") != bot.config["version"] or entry.get("sourceHash") != bot.source_hash:
            unpublished.append(bot)
    return unpublished


def check_governance(bots: list[Bot], root: Path, owner: str) -> None:
    owners = read_json(root / "bots" / "owners.json") if (root / "bots" / "owners.json").exists() else {"owners": []}
    banned = read_json(root / "bots" / "banned.json")
    banned_accounts = {entry["account"] for entry in banned.get("bannedOwners", [])}
    disqualified_names = disqualified_bot_names(banned)
    if owner in banned_accounts:
        raise ValidationError(f"owner `{owner}` is banned from submissions")
    catalog_entries = read_json(root / "bots" / "index.json").get("bots", []) if (root / "bots" / "index.json").exists() else []
    catalog_by_name = {entry["name"]: entry for entry in catalog_entries if is_current(entry)}
    submitted_bots = unpublished_bots(bots, catalog_entries)
    owner_by_bot = {name: record for record in owners.get("owners", []) for name in record.get("bots", [])}
    # Every name already known, with its owner, so a new name that only looks like another owner's is refused.
    known_skeletons: dict[str, tuple[str, dict[str, Any] | None]] = {}
    for name in [entry.get("name", "") for entry in catalog_entries] + list(owner_by_bot):
        if name:
            known_skeletons.setdefault(skeleton(name), (name, owner_by_bot.get(name)))
    versions_by_name: dict[str, list[str]] = {}
    hashes_by_version: dict[tuple[str, str], str] = {}
    for entry in catalog_entries:
        versions_by_name.setdefault(entry.get("name", ""), []).append(str(entry.get("version", "")))
        hashes_by_version.setdefault((entry.get("name", ""), str(entry.get("version", ""))), entry.get("sourceHash", ""))
    seen_skeletons: dict[str, str] = {}
    for bot in submitted_bots:
        if bot.name in disqualified_names:
            raise ValidationError(f"bot `{bot.name}` is disqualified")
        if any(member.name in disqualified_names for member in bot.team_members):
            raise ValidationError(f"team `{bot.name}` has a disqualified member")
        bot_skeleton = skeleton(bot.name)
        previous = seen_skeletons.get(bot_skeleton)
        if previous is not None and previous != bot.name:
            raise ValidationError(f"bot `{bot.name}` is confusable with `{previous}`")
        seen_skeletons[bot_skeleton] = bot.name
        known = known_skeletons.get(bot_skeleton)
        if known is not None and known[0] != bot.name and (known[1] is None or owner not in known[1].get("accounts", [])):
            raise ValidationError(f"bot `{bot.name}` is confusable with the existing bot `{known[0]}`")
        existing_owner = owner_by_bot.get(bot.name)
        if existing_owner is not None and owner not in existing_owner.get("accounts", []):
            raise ValidationError(f"bot `{bot.name}` belongs to owner `{existing_owner['ownerId']}`")
        # A version is numbers separated by dots. A version published before keeps its source, so going back to it is a
        # true rollback; any other new version is higher than every version of the name published before.
        submitted_version = version_key(str(bot.config["version"]))
        if submitted_version is None:
            raise ValidationError(f"bot `{bot.name}` version `{bot.config['version']}` must be numbers separated by dots, such as 1.0.0")
        published_hash = hashes_by_version.get((bot.name, str(bot.config["version"])))
        active_now = catalog_by_name.get(bot.name)
        if active_now is not None and active_now.get("version") == bot.config["version"] and active_now.get("sourceHash") != bot.source_hash:
            raise ValidationError(f"bot `{bot.name}` changed source without increasing its version")
        if published_hash is not None:
            if published_hash != bot.source_hash:
                raise ValidationError(f"bot `{bot.name}` version {bot.config['version']} was published before with other source; "
                                      f"give the changed source a new, higher version")
        else:
            earlier = [key for key in (version_key(v) for v in versions_by_name.get(bot.name, [])) if key is not None]
            if earlier and submitted_version <= max(earlier):
                raise ValidationError(f"bot `{bot.name}` version {bot.config['version']} must be higher than every earlier version, "
                                      f"the highest being {'.'.join(map(str, max(earlier)))}")
        previous = catalog_by_name.get(bot.name)
        if previous is not None and previous.get("version") == bot.config["version"] and previous.get("sourceHash") != bot.source_hash:
            raise ValidationError(f"bot `{bot.name}` changed source without increasing its version")
    # The slots count the owner's active bots already in the catalog as well as the new ones in this submission.
    owner_record = next((record for record in owners.get("owners", []) if owner in record.get("accounts", [])), None)
    owned = set(owner_record.get("bots", [])) if owner_record else set()
    already_active = {name for name in catalog_by_name if name in owned}
    new_names = {bot.name for bot in submitted_bots if bot.name not in owner_by_bot}
    limit = int(owner_record.get("slotLimit", DEFAULT_SLOT_LIMIT)) if owner_record else DEFAULT_SLOT_LIMIT
    if new_names and len(already_active | new_names) > limit:
        raise ValidationError(f"owner `{owner}` would have {len(already_active | new_names)} active bots, more than the limit of {limit}")


def generated_catalog(bots: list[Bot], root: Path, owner: str, generated_at: datetime | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    generated_at = generated_at or datetime.now(UTC)
    disqualified_names = disqualified_bot_names(read_json(root / "bots" / "banned.json"))
    # Disqualified bots, and teams with a disqualified member, stay in the tree but are published as disqualified.
    excluded = excluded_bot_names(bots, disqualified_names)
    existing_owners = read_json(root / "bots" / "owners.json") if (root / "bots" / "owners.json").exists() else {"schemaVersion": 1, "owners": []}
    existing_catalog = read_json(root / "bots" / "index.json") if (root / "bots" / "index.json").exists() else {"bots": []}
    owner_by_bot = {bot_name: record["ownerId"] for record in existing_owners.get("owners", []) for bot_name in record.get("bots", [])}
    records: dict[str, list[str]] = {}
    for bot in bots:
        bot_owner = owner_by_bot.get(bot.name, owner)
        records.setdefault(bot_owner, []).append(bot.name)
    owners = {
        record["ownerId"]: {
            "accounts": record.get("accounts", []),
            "bots": set(record.get("bots", [])),
            **({"slotLimit": record["slotLimit"]} if "slotLimit" in record else {}),
        }
        for record in existing_owners.get("owners", [])
    }
    for owner_id, names in records.items():
        owner_record = owners.setdefault(owner_id, {"accounts": [owner_id], "bots": set()})
        owner_record["bots"].update(names)
    current_by_name = {bot.name: bot for bot in bots}
    active_names = current_by_name.keys() - excluded
    # A retired or disqualified bot's name stays reserved for its owner, but it occupies no active slot.
    owner_data = {
        "schemaVersion": 1,
        "owners": [
            {
                "ownerId": owner_id,
                "accounts": owner_record["accounts"],
                "bots": sorted(owner_record["bots"]),
                "activeSlots": len(owner_record["bots"] & active_names),
                **({"slotLimit": owner_record["slotLimit"]} if "slotLimit" in owner_record else {}),
            }
            for owner_id, owner_record in sorted(owners.items())
        ],
    }
    today = generated_at.date().isoformat()
    # Each bot version has one entry whose status is its current state: active or disqualified while it is the
    # bot's version in the tree, otherwise superseded or retired, or disqualified while its name is banned.
    history = []
    published_entries: dict[tuple[Any, Any], dict[str, Any]] = {}
    held_by_name = {}
    for entry in existing_catalog.get("bots", []):
        name, version, status = entry.get("name"), entry.get("version"), entry.get("status")
        current = current_by_name.get(name)
        if is_current(entry) and status == "inactive":
            held_by_name[name] = entry
        if is_current(entry) or status == "disqualified":
            published_entries.setdefault((name, version), entry)
        if current is not None and current.config["version"] == version:
            continue  # the current version is published again below
        if is_current(entry) or status == "disqualified":
            if name in disqualified_names:
                status = "disqualified"
            else:
                status = "retired" if current is None else "superseded"
        historical = entry | {"status": status}
        if status != "inactive":
            historical.pop("inactiveReason", None)
        history.append(historical)
    published = []
    for bot in sorted(bots, key=lambda item: item.name.casefold()):
        previous = published_entries.get((bot.name, bot.config["version"]))
        status = "disqualified" if bot.name in excluded else "active"
        team_members = list(bot.team_member_identities)
        entry = {"name": bot.name, "version": bot.config["version"], "platform": bot.platform, "path": bot.directory.relative_to(root).as_posix(), "sourceHash": bot.source_hash, "owner": owner_by_bot.get(bot.name, owner), "authors": bot.config["authors"], "addedAt": previous.get("addedAt", today) if previous else today, "status": status, "teamMembers": team_members}
        if bot.game_types is not None:
            entry["gameTypes"] = bot.game_types  # the rankings it enters; absent means every game type for its kind
        held = held_by_name.get(bot.name)
        if status == "active" and held:
            entry.update(status="inactive", inactiveReason=held["inactiveReason"])
        published.append(entry)
    catalog = {"schemaVersion": 1, "generatedAt": generated_at.replace(microsecond=0).isoformat().replace("+00:00", "Z"), "commit": os.environ.get("GITHUB_SHA", "local"), "bots": history + project_availability(published)}
    return catalog, owner_data


def check_submission_paths(bots: list[Bot], root: Path, changed_paths: list[str]) -> None:
    """Refuse to publish a bot the merged pull request did not change, which another pull request must publish."""
    catalog_entries = read_json(root / "bots" / "index.json").get("bots", []) if (root / "bots" / "index.json").exists() else []
    changed = [path.strip().strip("/") for path in changed_paths if path.strip()]
    for bot in unpublished_bots(bots, catalog_entries):
        folder = bot.directory.relative_to(root).as_posix()
        if not any(path == folder or path.startswith(folder + "/") for path in changed):
            raise ValidationError(f"bot `{bot.name}` is not part of this pull request; its own publish run publishes it")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--generate", action="store_true")
    parser.add_argument("--skip-governance", action="store_true", help="Validate all bots without attributing unpublished changes to the supplied owner")
    parser.add_argument("--generated-at", help="UTC timestamp for reproducible catalog verification")
    parser.add_argument("--submission-paths", type=Path,
                        help="With --generate: a file listing the paths the merged pull request changed, one per line; "
                             "every unpublished bot must be among them, so no other pull request's bot is given to --owner")
    arguments = parser.parse_args()
    if arguments.skip_governance and arguments.generate:
        parser.error("--skip-governance cannot be used with --generate")
    generated_at = None
    if arguments.generated_at:
        if not arguments.generate:
            parser.error("--generated-at requires --generate")
        try:
            generated_at = datetime.fromisoformat(arguments.generated_at.replace("Z", "+00:00"))
        except ValueError:
            parser.error("--generated-at must be an ISO 8601 UTC timestamp")
        if generated_at.tzinfo is None or generated_at.utcoffset() != timedelta(0):
            parser.error("--generated-at must use UTC")
    root = arguments.root.resolve()
    try:
        bots = resolve_teams([validate_bot(platform, directory, smoke=arguments.smoke) for platform, directory in bot_directories(root)])
        if not arguments.skip_governance:
            check_governance(bots, root, arguments.owner)
        if arguments.generate and arguments.submission_paths:
            check_submission_paths(bots, root, arguments.submission_paths.read_text(encoding="utf-8").splitlines())
        if arguments.generate:
            catalog, owners = generated_catalog(bots, root, arguments.owner, generated_at)
            (root / "bots" / "index.json").write_text(json.dumps(catalog, indent=2) + "\n", encoding="utf-8")
            (root / "bots" / "owners.json").write_text(json.dumps(owners, indent=2) + "\n", encoding="utf-8")
    except ValidationError as error:
        print(f"validation failed: {error}", file=sys.stderr)
        return 1
    print(f"validated {len(bots)} bot(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
