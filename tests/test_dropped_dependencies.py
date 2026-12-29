"""
tests/test_dropped_dependencies.py

The Hyprland and sway providers talk to the compositor's socket themselves, so
the package neither imports 'hyprpy' or 'i3ipc' nor declares them as
dependencies. These tests fail if one of them comes back:

- no module under src/xwaykeyz has an 'import' or 'from ... import' statement
  for it, at any depth (a lazy import inside a function counts);
- the dependencies list in pyproject.toml has no entry for it.

'i3ipc' brought 'python-xlib' along, which the X11 provider needs on its own
account: it must stay in the list.
"""
import ast
import pathlib
import re

import pytest

REPO_DIR = pathlib.Path(__file__).resolve().parent.parent
SOURCE_ROOT = REPO_DIR / 'src' / 'xwaykeyz'
DROPPED = ['hyprpy', 'i3ipc']


def imported_top_names(tree):
    """Top-level package names of every import statement in the tree."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name.split('.')[0]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.module.split('.')[0]


@pytest.mark.parametrize('dropped', DROPPED)
def test_no_module_imports_it(dropped):
    offenders = []
    for path in sorted(SOURCE_ROOT.rglob('*.py')):
        tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
        if dropped in set(imported_top_names(tree)):
            offenders.append(str(path.relative_to(REPO_DIR)))
    assert offenders == [], f"modules importing {dropped}: {offenders}"


@pytest.mark.parametrize('dropped', DROPPED)
def test_pyproject_does_not_declare_it(dropped):
    text = (REPO_DIR / 'pyproject.toml').read_text(encoding='utf-8')
    dependencies = text.split('\ndependencies = [', 1)[1].split('\n]', 1)[0]
    names = [re.split(r'[\s<>=!~;\[]', entry, maxsplit=1)[0].lower()
             for entry in re.findall(r'"([^"]+)"', dependencies)]
    # The list was found and read: the keymapper has dependencies of its own
    assert 'evdev' in names and 'python-xlib' in names, names
    assert dropped not in names, names
