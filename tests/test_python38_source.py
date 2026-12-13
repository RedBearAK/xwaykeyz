"""
tests/test_python38_source.py

xwaykeyz declares requires-python >= 3.8, while CI and development run a
newer Python, where the code below works. These tests read every source file
under src/xwaykeyz as Python 3.8 would:

- The file parses with ast.parse(feature_version=(3, 8)): no match statement
  or other syntax that check knows to be newer than 3.8.
- No subscript of a builtin type (list[...], dict[...], tuple[...], set[...],
  frozenset[...], type[...]) sits where Python evaluates it, and no X | Y
  union sits in an evaluated annotation. An annotation is evaluated when it
  belongs to a module or class level assignment, or to a function's
  parameters or return value, in a file without
  'from __future__ import annotations'. Annotations of local variables in a
  function body are never evaluated and may use both.
- Outside annotations, no X | Y union of builtin types: both sides builtin
  type names (int, str, bytes, dict, ...), or one side None and the other a
  builtin type name, as in 'Alias = int | None' or 'isinstance(x, int | str)'.
  Unions of other operands (int flags, sets, OrderedSet) are left alone.
Python 3.8 raises TypeError for these when the module is imported or the
code runs.

What this cannot catch:
- unions outside annotations whose operands are not builtin type names
  (a class of the package or of the standard library, 'Alias = Path | None');
- subscripts of standard library classes, collections.abc or re
  (collections.deque[...], collections.abc.Callable[...], re.Pattern[...]);
- syntax the running parser lets through under feature_version=(3, 8),
  which is best effort: f-strings reusing the outer quote (PEP 701),
  starred subscripts, relaxed decorator expressions, parenthesised context
  managers;
- library calls newer than 3.8 (str.removeprefix, functools.cache,
  zip(strict=...));
- dependencies that need a newer Python.
Importing every module on a real Python 3.8 covers more; see the PR that
added this file.
"""
import ast
import pathlib

SOURCE_ROOT = pathlib.Path(__file__).resolve().parent.parent / 'src' / 'xwaykeyz'
BUILTIN_GENERICS = {'list', 'dict', 'tuple', 'set', 'frozenset', 'type'}
# Builtin names that are types, for unions outside annotations
BUILTIN_TYPES = BUILTIN_GENERICS | {
    'int', 'str', 'bytes', 'bytearray', 'bool', 'float', 'complex', 'object',
    'memoryview', 'range', 'slice'}


def source_files():
    return sorted(SOURCE_ROOT.rglob('*.py'))


def has_future_annotations(tree):
    return any(isinstance(node, ast.ImportFrom) and node.module == '__future__'
               and any(alias.name == 'annotations' for alias in node.names)
               for node in tree.body)


def annotations_by_kind(tree):
    """(evaluated, unevaluated) sets of annotation node ids, by where they sit."""
    evaluated, unevaluated = set(), set()
    future = has_future_annotations(tree)

    def mark(annotation, is_evaluated):
        if annotation is not None:
            target = evaluated if is_evaluated and not future else unevaluated
            target.update(id(sub) for sub in ast.walk(annotation))

    def visit(body, in_function):
        for node in body:
            if isinstance(node, ast.AnnAssign):
                mark(node.annotation, not in_function)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args = node.args
                for arg in (getattr(args, 'posonlyargs', []) + args.args + args.kwonlyargs
                            + [args.vararg, args.kwarg]):
                    if arg is not None:
                        mark(arg.annotation, True)
                mark(node.returns, True)
                visit(node.body, True)
            elif isinstance(node, ast.ClassDef):
                visit(node.body, False)
            else:
                for field in ('body', 'orelse', 'finalbody', 'handlers'):
                    inner = getattr(node, field, None)
                    if isinstance(inner, list):
                        visit([child for child in inner if isinstance(child, ast.AST)], in_function)
    visit(tree.body, False)
    return evaluated, unevaluated


def is_builtin_type_name(node):
    return isinstance(node, ast.Name) and node.id in BUILTIN_TYPES


def is_none(node):
    return isinstance(node, ast.Constant) and node.value is None


def is_builtin_type_union(node):
    """X | Y with both sides builtin type names, or None and one."""
    if not (isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr)):
        return False
    sides = (node.left, node.right)
    return (any(is_builtin_type_name(side) for side in sides)
            and all(is_builtin_type_name(side) or is_none(side) for side in sides))


def newer_than_python38(tree):
    """(line, text) of each builtin subscript or X | Y union Python evaluates."""
    evaluated, unevaluated = annotations_by_kind(tree)
    found = []
    for node in ast.walk(tree):
        if id(node) in unevaluated:
            continue
        builtin_subscript = (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name)
                             and node.value.id in BUILTIN_GENERICS)
        annotation_union = (id(node) in evaluated and isinstance(node, ast.BinOp)
                            and isinstance(node.op, ast.BitOr))
        if builtin_subscript or annotation_union or is_builtin_type_union(node):
            found.append((node.lineno, ast.dump(node)[:120]))
    return found


def test_source_parses_as_python38():
    failures = []
    for path in source_files():
        try:
            ast.parse(path.read_text(encoding='utf-8'), filename=str(path), feature_version=(3, 8))
        except SyntaxError as err:
            failures.append(f'{path.relative_to(SOURCE_ROOT)}:{err.lineno}: {err.msg}')
    assert failures == [], failures


def test_no_builtin_generics_or_unions_where_python38_evaluates_them():
    failures = []
    for path in source_files():
        tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
        failures += [f'{path.relative_to(SOURCE_ROOT)}:{line}: {text}'
                     for line, text in newer_than_python38(tree)]
    assert failures == [], failures


def test_the_checks_see_what_they_look_for():
    """The walker flags each evaluated shape and passes the unevaluated ones."""
    flagged = [
        'cache: dict[str, int] = {}',
        'class Probe:\n    items: list[int] = []',
        'def probe(items: list[int]): pass',
        'def probe() -> tuple[int, int]: pass',
        'def probe(*items: set[int]): pass',
        'def probe(value: int | None): pass',
        'Alias = frozenset[str]',
        'def probe(x):\n    return isinstance(x, type[int])',
        'if True:\n    cache: dict[str, int] = {}',
        'def outer():\n    class Inner:\n        items: list[int] = []',
        'Alias = int | None',
        'def probe(x):\n    return isinstance(x, int | str)',
        'Alias = None | bytes',
        'Alias = float | str | None',
        'def probe(x=bool | None): pass',
        "handlers = {'text': str | bytes, 'count': 3}",
        'value = cast(object | dict, data)',
    ]
    passed = [
        'def probe():\n    local: list[int] = []',
        'from __future__ import annotations\ncache: dict[str, int] = {}',
        'from __future__ import annotations\ndef probe(items: list[int]) -> int | None: pass',
        "cache: 'dict[str, int]' = {}",
        'from typing import Dict\ncache: Dict[str, int] = {}',
        'flags = 1 | 2',
        'names = {1} | {2}',
        'value = items[0]',
        'mask = FLAG_SHIFT | FLAG_CONTROL | 0x40',
        'merged = OrderedSet(first) | OrderedSet(second)',
        'Alias = Path | None',
        'value = len(items) | 4',
        'state = None | flags',
        'def probe():\n    local: int | None = 1',
        "kinds = {'int'} | {'str', 'bytes'}",
    ]
    for source in flagged:
        assert newer_than_python38(ast.parse(source)), source
    for source in passed:
        assert newer_than_python38(ast.parse(source)) == [], source
    try:
        ast.parse('match value:\n    case 1:\n        pass', feature_version=(3, 8))
    except SyntaxError:
        pass
    else:
        raise AssertionError('a match statement parsed as 3.8')


# End of file #
