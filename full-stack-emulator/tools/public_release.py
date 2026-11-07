#!/usr/bin/env python3
"""Check and optionally archive the public source; standard library only."""

import argparse
import ipaddress
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED_DIRS = {
    ".git", ".agents", ".codex", ".aws", ".ssh", ".venv", "venv",
    "node_modules", ".npm-cache", "__pycache__", ".pytest_cache",
    ".validation-deps", "dist", "build", "vendor", "infra",
}
SOURCE_SUFFIXES = {".py", ".js", ".jsx", ".mjs", ".json", ".md", ".c", ".h", ".txt", ".sh", ".html", ".css", ".yaml", ".yml", ".ts", ".tsx"}
EXCLUDED_FILES = {
    "backend/emulator_config.json", "backend/emulator_config_old.json",
    "backend/emulator_runtime.json", "backend/tools/emulator_config.generated.json",
}
# Character classes keep this detector from flagging its own source code.
PROJECT_NAME = re.compile(r"nys[e]rda|p5[-_ ]?2|\bsb[i]r\b|\bp2[c]p-\d+", re.I)
SITE_DEVICE = re.compile(r"Climate[ _]Master[ _]SP\d|Nordic[ _]SP\d|TES[WC][ _]SP\d|\b0?2270\d{2}\b", re.I)
IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")
PERSONAL_PATH = re.compile(r"(?<![A-Za-z])[A-Za-z]:[\\/]|/(?:home|Users)/[\w.-]+", re.I)
EMAIL = re.compile(r"[\w.+%-]+@[\w.-]+\.[A-Za-z]{2,}")
PRIVATE_KEY = re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----")
TOKEN = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"AKIA[A-Z0-9]{16}|sk-[A-Za-z0-9_-]{20,})\b"
)
ASSIGNED_SECRET = re.compile(
    r'''(?i)["']?(?:password|passwd|api[_-]?key|access[_-]?token|client[_-]?secret)["']?'''
    r'''\s*[:=]\s*["'][^"'\r\n]{4,}["']'''
)
EXAMPLE_NETWORKS = tuple(ipaddress.ip_network(net) for net in (
    "192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24",
))


def source_files(root=ROOT):
    for directory, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(name for name in dirs
                         if name not in EXCLUDED_DIRS
                         and not (Path(directory) / name).is_symlink())
        for name in sorted(files):
            path = Path(directory) / name
            relative = path.relative_to(root).as_posix()
            if (path.is_symlink() or relative in EXCLUDED_FILES
                    or relative.startswith("backend/tools/")
                    or (relative.startswith("backend/src/scheduler/modes/") and path.suffix == ".json")
                    or relative == "backend/tests/test_scheduling_startup.py"):
                continue
            if name.startswith(".env") and not name.endswith(".example"):
                continue
            if path.suffix not in SOURCE_SUFFIXES and name not in {".gitignore", ".env.example"}:
                continue
            yield path


def findings(relative, content):
    if PROJECT_NAME.search(relative) or SITE_DEVICE.search(relative):
        yield f"{relative}: identifying filename"
    for number, line in enumerate(content.splitlines(), 1):
        # Never echo a potential secret into the build log.
        for label, pattern in (("project identifier", PROJECT_NAME),
                               ("installation device identifier", SITE_DEVICE),
                               ("personal filesystem path", PERSONAL_PATH),
                               ("email address", EMAIL), ("private key", PRIVATE_KEY),
                               ("access token", TOKEN), ("assigned credential", ASSIGNED_SECRET)):
            if pattern.search(line):
                yield f"{relative}:{number}: {label}"
        for match in IPV4.finditer(line):
            try:
                address = ipaddress.ip_address(match.group())
            except ValueError:
                continue
            if (not address.is_loopback and not address.is_unspecified
                    and str(address) != "255.255.255.255"
                    and not any(address in network for network in EXAMPLE_NETWORKS)):
                yield f"{relative}:{number}: non-example network address"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="write a ZIP only after checks pass")
    args = parser.parse_args()
    # The Git-aware audit scans all candidate file types, IPv6, names and URLs.
    # Refuse to archive when this required check cannot run.
    try:
        audit = subprocess.run(["node", str(ROOT / "tools" / "git_privacy.mjs"),
                                "--working-tree"], cwd=ROOT, check=False)
    except OSError:
        print("Node.js is required for the complete privacy audit.", file=sys.stderr)
        return 1
    if audit.returncode:
        return audit.returncode
    # Scan exactly the bytes that will be archived, avoiding changes between steps.
    entries = []
    errors = []
    for path in source_files():
        relative = path.relative_to(ROOT).as_posix()
        data = path.read_bytes()
        try:
            content = data.decode("utf-8-sig")
        except UnicodeError:
            errors.append(f"{relative}: source is not UTF-8 text")
            continue
        errors.extend(findings(relative, content))
        entries.append((relative, data))
    if errors:
        print("Public source check failed:", file=sys.stderr)
        print("\n".join(errors), file=sys.stderr)
        return 1
    print(f"Public source check passed: {len(entries)} files; no flagged identifiers or secrets.")
    if args.output:
        output = args.output.resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        # Refuse to overwrite any existing output or source file.
        with zipfile.ZipFile(output, "x", compression=zipfile.ZIP_DEFLATED) as archive:
            for relative, data in entries:
                info = zipfile.ZipInfo(f"full-stack-emulator/{relative}")
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = (0o100755 if relative.endswith(".sh") else 0o100644) << 16
                archive.writestr(info, data)
        print(f"Wrote {output.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
