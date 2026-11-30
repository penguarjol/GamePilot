#!/usr/bin/env python3
"""GamePilot base-10 semantic version rollover helper.

Rule:
- Patch rolls over at 10 (valid patch values are 0..9).
  If PATCH >= 9, set PATCH = 0 and increment MINOR.
- Minor rolls over at 10 (valid minor values are 0..9).
  If MINOR >= 10 (after increment or already >= 10), set MINOR = 0 and increment MAJOR.

Examples:
  (none)  -> 1.0.0
  v3.4.0  -> 3.4.1
  v3.4.8  -> 3.4.9
  v3.4.9  -> 3.5.0
  v3.4.11 -> 3.5.0
  v3.9.9  -> 4.0.0
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from typing import Optional


SEMVER_RE = re.compile(r"^[vV]?(\d+)\.(\d+)\.(\d+)$")


def compute_next_version(latest_tag: Optional[str]) -> str:
    """Compute the next base-10 rollover version from the latest git tag."""
    if latest_tag is None or not latest_tag.strip():
        return "1.0.0"

    raw = latest_tag.strip()
    match = SEMVER_RE.match(raw)
    if not match:
        raise ValueError(f"Unsupported version/tag format: {latest_tag!r}")

    major, minor, patch = int(match.group(1)), int(match.group(2)), int(match.group(3))

    if minor >= 10:
        major += 1
        minor = 0
        patch = 0
    elif patch >= 9:
        patch = 0
        minor += 1
        if minor >= 10:
            minor = 0
            major += 1
    else:
        patch += 1

    return f"{major}.{minor}.{patch}"


def get_latest_git_tag() -> Optional[str]:
    """Return the highest semantic v*.*.* git tag, or None if none exist."""
    proc = subprocess.run(
        ["git", "tag", "--list", "v[0-9]*.[0-9]*.[0-9]*", "--sort=-v:refname"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    for line in proc.stdout.splitlines():
        tag = line.strip()
        if tag and SEMVER_RE.match(tag):
            return tag
    return None


def run_self_test() -> None:
    cases = [
        (None, "1.0.0"),
        ("", "1.0.0"),
        ("v0.0.0", "0.0.1"),
        ("v3.4.0", "3.4.1"),
        ("3.4.8", "3.4.9"),
        ("v3.4.8", "3.4.9"),
        ("v3.4.9", "3.5.0"),
        ("v3.4.11", "3.5.0"),
        ("v3.8.9", "3.9.0"),
        ("v3.9.0", "3.9.1"),
        ("v3.9.8", "3.9.9"),
        ("v3.9.9", "4.0.0"),
        ("v3.9.12", "4.0.0"),
        ("v3.10.0", "4.0.0"),
        ("v9.9.9", "10.0.0"),
    ]
    for raw, expected in cases:
        actual = compute_next_version(raw)
        assert actual == expected, f"compute_next_version({raw!r}) == {actual!r}, expected {expected!r}"

    for bad in ["invalid", "v1.2", "v1.2.3-beta"]:
        try:
            compute_next_version(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"Expected ValueError for {bad!r}")

    print(f"next_version.py self-test PASSED ({len(cases)} rollover cases verified)")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Compute next base-10 rollover version.")
    parser.add_argument("latest_tag", nargs="?", default=None, help="Latest git tag (e.g. v3.4.11)")
    parser.add_argument("--self-test", action="store_true", help="Run rollover unit self-tests")
    args = parser.parse_args(argv)

    if args.self_test:
        run_self_test()
        return 0

    tag = args.latest_tag if args.latest_tag is not None else get_latest_git_tag()
    print(compute_next_version(tag))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
