#!/usr/bin/env python3
"""Run pytest in a subprocess isolated from terminal Ctrl-C quirks on Windows."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def _candidate_openssl_dirs() -> list[str]:
    candidates = [
        r"C:\Program Files\OpenSSL-Win64\bin",
        r"C:\Program Files\Git\usr\bin",
    ]
    return [candidate for candidate in candidates if Path(candidate).is_dir()]


def _build_env() -> dict[str, str]:
    env = dict(os.environ)
    if os.name == "nt":
        extra_dirs = _candidate_openssl_dirs()
        if extra_dirs:
            path_parts = extra_dirs + [env.get("PATH", "")]
            env["PATH"] = os.pathsep.join(part for part in path_parts if part)
    return env


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    cmd = [sys.executable, "-m", "pytest", *sys.argv[1:]]
    kwargs = {
        "cwd": str(repo_root),
        "env": _build_env(),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

    completed = subprocess.run(cmd, **kwargs)
    if completed.stdout:
        sys.stdout.write(completed.stdout)
    if completed.stderr:
        sys.stderr.write(completed.stderr)
    return int(completed.returncode)


if __name__ == "__main__":
    raise SystemExit(main())