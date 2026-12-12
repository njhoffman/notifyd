#!/usr/bin/env python3
"""Write the files made from the command line's spec: share/man/man1/notifyd.1 and notifyd-send.1, and the
command list in README.md (between its `notifyd --help` markers). `--check` writes nothing and exits 1 when
one is out of date (the tests check the same)."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))

from notifyd.cli import build_parser  # noqa: E402
from notifyd.helptext import render  # noqa: E402
from notifyd.manpage import manpage  # noqa: E402

BEGIN = '<!-- notifyd --help: written by `just docs` -->'
END = '<!-- end of notifyd --help -->'


def readme(text):
    """README.md's TEXT with the block between the markers made anew."""
    head, _, rest = text.partition(BEGIN)
    _, _, tail = rest.partition(END)
    block = render(build_parser(), width=100, color=False)
    return f'{head}{BEGIN}\n```\n{block}```\n{END}{tail}'


def expected():
    """{path: the text it should have}."""
    man = ROOT / 'share' / 'man' / 'man1'
    return {man / 'notifyd.1': manpage('notifyd'), man / 'notifyd-send.1': manpage('notifyd-send'),
            ROOT / 'README.md': readme((ROOT / 'README.md').read_text())}


def main(argv):
    stale = [path for path, text in expected().items() if not path.exists() or path.read_text() != text]
    if '--check' in argv:
        for path in stale:
            print(f'{path.relative_to(ROOT)} is out of date: run just docs', file=sys.stderr)
        return 1 if stale else 0
    for path, text in expected().items():
        if path in stale:
            path.write_text(text)
            print(f'wrote {path.relative_to(ROOT)}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
