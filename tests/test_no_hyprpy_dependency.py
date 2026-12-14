"""
tests/test_no_hyprpy_dependency.py

The Hyprland provider talks to Hyprland's command socket itself, so the
package neither imports 'hyprpy' nor declares it as a dependency. These tests
fail if either comes back:

- no module under src/xwaykeyz has an 'import hyprpy' or 'from hyprpy ...'
  statement, at any depth (a lazy import inside a function counts);
- the dependencies list in pyproject.toml has no 'hyprpy' entry.

The 'hyprpy_no_window' context value is a string user configs may match and
is not an import, so it is not affected.
"""
import ast
import pathlib
import re

REPO_DIR = pathlib.Path(__file__).resolve().parent.parent
SOURCE_ROOT = REPO_DIR / 'src' / 'xwaykeyz'


def imported_top_names(tree):
    """Top-level package names of every import statement in the tree."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name.split('.')[0]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.module.split('.')[0]


def test_no_module_imports_hyprpy():
    offenders = []
    for path in sorted(SOURCE_ROOT.rglob('*.py')):
        tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
        if 'hyprpy' in set(imported_top_names(tree)):
            offenders.append(str(path.relative_to(REPO_DIR)))
    assert offenders == [], f"modules importing hyprpy: {offenders}"


def test_pyproject_does_not_declare_hyprpy():
    text = (REPO_DIR / 'pyproject.toml').read_text(encoding='utf-8')
    dependencies = text.split('\ndependencies = [', 1)[1].split('\n]', 1)[0]
    names = [re.split(r'[\s<>=!~;\[]', entry, 1)[0].lower()
             for entry in re.findall(r'"([^"]+)"', dependencies)]
    # The list was found and read: the keymapper has dependencies of its own
    assert 'evdev' in names, names
    assert 'hyprpy' not in names, names
