#!/usr/bin/env python3
"""Scan publishable working files and reachable Git history without printing secrets.

Requires Gitleaks 8.30.1 on PATH. The working snapshot includes untracked, non-ignored
files, but excludes deleted files and local ignored credentials.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    executable = shutil.which('gitleaks')
    if executable is None:
        print('Install Gitleaks 8.30.1 and put gitleaks on PATH (see SECURITY.md).')
        return 2
    config = root / '.gitleaks.toml'
    common = [executable, '--config', str(config), '--redact=100', '--no-banner']
    names = subprocess.check_output(
        ['git', 'ls-files', '-c', '-o', '--exclude-standard', '-z'], cwd=root
    ).split(b'\0')
    with tempfile.TemporaryDirectory(prefix='nodetrust-public-scan-') as directory:
        snapshot = Path(directory)
        for raw_name in set(names):
            if not raw_name:
                continue
            relative = Path(os.fsdecode(raw_name))
            source = root / relative
            if source.is_symlink():
                # Never follow a tracked symlink into local credentials or another repository.
                print('Publishable symlink requires manual review:', relative)
                return 2
            if not source.is_file():
                continue
            if not source.resolve().is_relative_to(root):
                print('Publishable path resolves outside the repository:', relative)
                return 2
            destination = snapshot / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
        print('Scanning publishable working files...', flush=True)
        working = subprocess.run([*common, 'dir', '.'], cwd=snapshot, check=False)
    print('Scanning all reachable Git history...', flush=True)
    history = subprocess.run([*common, 'git', '--log-opts=--all', '.'], cwd=root, check=False)
    # Do not allow a findings/error status from either scan to be hidden by the other.
    return max(working.returncode, history.returncode)


if __name__ == '__main__':
    raise SystemExit(main())
