#!/usr/bin/env python3
"""Locate QSS rules and Python references without importing Qt."""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tests.ui_kit._qss_parse import (  # noqa: E402
    iter_located_qss_rules, iter_style_fragments, split_selector_list,
)

_TOKEN = re.compile(r"\{\{([A-Z0-9_]+)\}\}")
_STATE = re.compile(r'::?[\w-]+|\[[^]]+\]')


def _python_references(words):
    alternatives = "|".join(map(re.escape, sorted(words)))
    pattern = re.compile(rf"(?<![\w-])(?:{alternatives})(?![\w-])")
    for tree in ('mf4_analyzer', 'tests'):
        for path in sorted((REPO / tree).rglob('*.py')):
            for line, text in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
                if pattern.search(text):
                    yield f'{path.relative_to(REPO)}:{line}', text.strip()


def _value_sources(tokens):
    kit = REPO / 'mf4_analyzer/ui_kit'
    files = [kit / name for name in ('control_style.py', 'ultraview_style.py', 'icons.py')]
    files.extend(sorted((kit / 'themes').glob('*.py')))
    pattern = re.compile(r'[\"\'](' + '|'.join(map(re.escape, sorted(tokens))) + r')[\"\']\s*[:,]')
    for path in files:
        for line, text in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
            if pattern.search(text):
                yield f'{path.relative_to(REPO)}:{line}', text.strip()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('query', help='objectName, selector text, or template key')
    query = parser.parse_args(argv).query.strip()
    if not query:
        parser.error('query cannot be empty')
    name = query.removeprefix('#')
    word = re.fullmatch(r'[\w-]+', name)
    id_match = re.compile(rf'#{re.escape(name)}(?![\w-])') if word else None
    tokens = set()
    ids = set(re.findall(r'#([\w-]+)', query))
    if word:
        ids.add(name)
    found = False
    for index, part in enumerate(iter_style_fragments(), 1):
        for line, group, body in iter_located_qss_rules(part.text):
            keys = set(_TOKEN.findall(body))
            selectors = split_selector_list(group)
            for selector in selectors:
                matches = name in keys or (id_match.search(selector) if id_match else query in selector)
                if not matches:
                    continue
                found = True
                states = ', '.join(_STATE.findall(selector)) or 'rest'
                print(f'{index:02d} {part.path}:{line}  {selector}  [{states}]')
                print(f'    {" ".join(body.split())}')
                tokens.update(keys)
                ids.update(re.findall(r'#([\w-]+)', selector))
    if word and name.isupper():
        tokens.add(name)
    if tokens:
        for location, text in _value_sources(tokens):
            found = True
            print(f'value {location}  {text}')
    words = {name} if word and not name.isupper() else ids | tokens
    if words:
        references = dict(_python_references(words))
        if word and not name.isupper():
            owners = {
                match.group(1) for text in references.values()
                if (match := re.search(r"\bself\.(\w+)\.setObjectName\(", text))
            }
            if owners:
                references.update(_python_references(owners))
        for location, text in sorted(references.items()):
            found = True
            print(f'python {location}  {text}')
    print('静态引用仅供定位。动态拼接需核对，最终样式取决于 Qt 匹配和级联。')
    return 0 if found else 1


if __name__ == '__main__':
    raise SystemExit(main())
