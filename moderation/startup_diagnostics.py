"""Extract shareable startup evidence without copying free-form bot or runner output."""

import re
import subprocess


FRAME = re.compile(r'''(?:"([^"\r\n]+)", line |([^\s()"'<>:/\\]+\.(?:java|cs|py|js|ts)):(?:line )?)([0-9]{1,7})\b''')
EXCEPTION = re.compile(
    r"(?:^|[\s:])(?:[A-Za-z0-9_.]+\.)?"
    r"(ModuleNotFoundError|ImportError|SyntaxError|NameError|TypeError|ValueError|RuntimeError|"
    r"FileNotFoundError|AttributeError|IndexError|KeyError|ZeroDivisionError|AssertionError|"
    r"NullPointerException|IllegalArgumentException|IllegalStateException|ClassNotFoundException|"
    r"NumberFormatException|InvalidOperationException|FileNotFoundException|NullReferenceException|"
    r"ArgumentException|ArgumentNullException|ArgumentOutOfRangeException|FormatException|"
    r"NotSupportedException|IndexOutOfRangeException|IOException|OverflowException|DivideByZeroException|"
    r"TypeInitializationException|ReferenceError)"
    r"(?=[:\s]|$)"
)
VERSION = re.compile(r"(?<![A-Za-z0-9])v?([0-9]{1,4}(?:\.[0-9]{1,5}){0,3}(?:-SNAPSHOT)?)(?![A-Za-z0-9])")


def startup_trace(stderr: str, source_names: set[str]) -> tuple[str, ...]:
    trace = []
    pending = None
    last_frame = -100
    for index, line in enumerate(stderr.splitlines()):
        if "[BOOTER]" not in line:
            continue
        message = line.split("[BOOTER]", 1)[1]
        for frame in FRAME.finditer(message):
            name = re.split(r"[/\\]", frame[1] or frame[2])[-1]
            if name in source_names and re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", name):
                if pending is not None and index - pending[0] <= 12:
                    trace.append(pending[1])
                    pending = None
                trace.append(f"{name}:{int(frame[3])}")
                last_frame = index
        if exception := EXCEPTION.search(message):
            if index - last_frame <= 12:
                trace.append(exception[1])
            else:
                pending = (index, exception[1])
    return tuple(trace)


def image_details(image: str) -> dict[str, str]:
    probe = """
printf 'Java '; java -version 2>&1 | head -n 1
printf 'Python '; python3 --version 2>&1 | head -n 1
printf '.NET '; DOTNET_CLI_HOME=/tmp dotnet --version 2>/dev/null | sed -n '/^[0-9]/p' | head -n 1
printf '\\nNode '; node --version 2>&1 | head -n 1
for jar in /opt/rumble-client/lib/rumble-client-*.jar; do
  if [ -f "$jar" ]; then printf 'Client %s\\n' "${jar##*/}"; fi
done
"""
    try:
        run = subprocess.run(
            ["docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
             "--cap-drop=ALL", "--security-opt=no-new-privileges", "--tmpfs", "/tmp:rw,nosuid,nodev,size=16m",
             "--user", "10001:10001", "--entrypoint", "sh", image, "-c", probe],
            capture_output=True, text=True, errors="replace", timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    versions = {}
    for line in run.stdout.splitlines():
        name, _, value = line.partition(" ")
        if name in ("Client", "Java", "Python", ".NET", "Node") and (match := VERSION.search(value)):
            versions[name] = match[1]
    return versions
