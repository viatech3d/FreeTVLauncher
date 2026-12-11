#!/usr/bin/env python3
"""Used by the release workflow: stamp version.json and check the sources.

  scripts/release.py <X.Y.Z> <owner/repository> [notes]
"""
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAX_NOTES = 200


def key(version):
    parts = version.split('.')
    if len(parts) != 3 or not all(p.isdigit() and str(int(p)) == p for p in parts):
        sys.exit(f'Bad version: {version} (expected X.Y.Z)')
    return tuple(int(p) for p in parts)


def main():
    version, repo = sys.argv[1], sys.argv[2]
    new = key(version)
    notes = ' '.join(sys.argv[3].split()) if len(sys.argv) > 3 else ''
    if len(notes) > MAX_NOTES:
        sys.exit(f'Notes too long: {len(notes)} characters (max {MAX_NOTES})')
    tags = subprocess.run(['git', '-C', str(ROOT), 'tag', '--list', 'v*.*.*'], capture_output=True,
                          text=True, check=True).stdout.split()
    newest = max((key(t[1:]) for t in tags), default=None)
    if newest and new <= newest:
        sys.exit(f'{version} is not newer than {".".join(map(str, newest))}')

    for f in sorted(ROOT.glob('locales/*.json')):
        json.loads(f.read_text(encoding='utf-8'))
    for f in [*ROOT.glob('*.py'), *ROOT.glob('modules/**/*.py')]:
        compile(f.read_bytes(), str(f), 'exec')

    data = {'version': version, 'date': datetime.now(timezone.utc).strftime('%Y-%m-%d'), 'repo': repo, 'notes': notes}
    (ROOT / 'version.json').write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
