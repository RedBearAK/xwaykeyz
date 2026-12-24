#!/usr/bin/env python3
"""
tests/test_conditional_check_pass.py

The load-time check of `when` conditionals (conditional_guard.check_conditional_names) used to
disassemble every function of the config's namespace once for each conditional, to find the globals
the config assigns at run time; with a config of Toshy's size that took seconds at every start. The
check now does that once per namespace in a pass. These tests hold the new check to the old one:

- Findings equal those of the old algorithm, kept here as a reference implementation, over generated
  config namespaces of three sizes: two namespaces whose conditionals are interleaved, functions of
  several shapes (plain, looping, one assigning a global, one whose nested function assigns one, a
  lambda), conditionals of several shapes (attribute test, helper call, nested lambda, a global set at
  run time), closures that share one code object, a conditional naming a name nobody defines, one
  naming two, one naming a global that only the other namespace assigns, a callable instance, None.
- The per-namespace work runs once per pass (counted through stand-ins, not timed), and no code object
  is disassembled twice for the same purpose in a pass.
- A missing name and a global assigned at run time are reported, or not, as before, with the same
  messages; an error handler that adds a function to the namespace during the pass is honoured for
  the conditionals after it, as before.
- An empty namespace, and a pass with no conditionals.

Runnable standalone and collectable by pytest (plain asserts).
"""
__version__ = '20261223'

import os
import dis
import sys
import types
import random
import builtins

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(os.path.dirname(TESTS_DIR), 'src')
sys.path.insert(0, SRC_DIR)

from xwaykeyz.lib import conditional_guard as guard  # noqa: E402


# ─── the old algorithm, as it was before the check pass ───────────────────────

def reference_names_in_code(code, ops):
    names = set()
    for instr in dis.get_instructions(code):
        if instr.opname in ops:
            names.add(instr.argval)
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            names |= reference_names_in_code(const, ops)
    return names


def reference_runtime_defined_globals(namespace):
    names = set()
    for obj in list(namespace.values()):
        if not isinstance(obj, types.FunctionType):
            continue
        if obj.__globals__ is not namespace:
            continue
        names |= reference_names_in_code(obj.__code__, frozenset(('STORE_GLOBAL',)))
    return names


def reference_find_missing_names(conditional):
    code = getattr(conditional, '__code__', None)
    namespace = getattr(conditional, '__globals__', None)
    if not isinstance(code, types.CodeType) or not isinstance(namespace, dict):
        return []
    builtin_names = set(dir(builtins))
    runtime_names = reference_runtime_defined_globals(namespace)
    missing_lst = []
    for name in sorted(reference_names_in_code(code, frozenset(('LOAD_GLOBAL', 'LOAD_NAME')))):
        if name in namespace or name in builtin_names or name in runtime_names:
            continue
        missing_lst.append(name)
    return missing_lst


def reference_reports(items):
    """What the old check_conditional_names() handed to report_failure(), in order."""
    reports = []
    for kind, name, conditional in items:
        if conditional is None:
            continue
        missing_lst = reference_find_missing_names(conditional)
        if not missing_lst:
            continue
        extra = ''
        if len(missing_lst) > 1:
            extra = f' (also missing: {", ".join(repr(n) for n in missing_lst[1:])})'
        reports.append((kind, name, missing_lst[0], f"name {missing_lst[0]!r} is not defined",
                        f'found at config load{extra}'))
    return reports


# ─── generated config namespaces ──────────────────────────────────────────────

FUNCTION_SHAPES = ('plain', 'global_setter', 'nested_setter', 'plain', 'loop')
CONDITIONAL_SHAPES = ('attribute', 'helper_call', 'nested_lambda', 'attribute', 'runtime_flag')
KINDS = ('keymap', 'modmap', 'keymap', 'multipurpose_modmap', 'keymap', 'timeout rule')


def function_name(label, index):
    return f'{label}_{FUNCTION_SHAPES[index % len(FUNCTION_SHAPES)]}_{index}'


def runtime_flag_name(label, index):
    return f'{label}_flag_{index}'


def build_config(label, function_count, conditional_count, seed, foreign_label):
    """
    A config-like namespace from generated source, and its (kind, name, conditional) items.
    `foreign_label` names the other namespace, whose run-time globals must count as missing here.
    """
    assert function_count >= 3
    rng = random.Random(seed)
    size_cycle = (1, 4, 2, 6, 1, 3, 9, 2)
    runtime_flags = []
    lines = ['import re', f'{label}_parts = ("alpha", "beta", "gamma")']
    for index in range(function_count):
        shape = FUNCTION_SHAPES[index % len(FUNCTION_SHAPES)]
        lines.append(f'def {function_name(label, index)}(ctx, depth=0):')
        if shape == 'global_setter':
            flag = runtime_flag_name(label, index)
            runtime_flags.append(flag)
            lines.append(f'    global {flag}')
            lines.append(f'    {flag} = bool(getattr(ctx, "wm_class", ""))')
        elif shape == 'nested_setter':
            flag = runtime_flag_name(label, index)
            runtime_flags.append(flag)
            lines.append('    def inner(value):')
            lines.append(f'        global {flag}')
            lines.append(f'        {flag} = value')
            lines.append(f'        return [len(part) for part in {label}_parts if part]')
            lines.append('    inner(depth)')
        for stmt in range(size_cycle[index % len(size_cycle)] + rng.randrange(2)):
            if shape == 'loop':
                lines.append(f'    for step in range(depth + {stmt}):')
                lines.append(f'        depth += step * {stmt + 1}')
            else:
                lines.append(f'    depth = depth + len(str(ctx)) * {stmt} - abs(depth % {stmt + 2})')
        lines.append('    return depth')
    lines.append(f'{label}_pick_first = lambda seq: seq[0] if seq else None')
    lines.append(f'class {label}_Matcher:')
    lines.append('    def __call__(self, ctx):')
    lines.append('        return True')
    lines.append(f'def {label}_make_conditional(wanted):')
    lines.append('    def made_conditional(ctx):')
    lines.append(f'        return wanted in ctx.wm_class and {function_name(label, 0)}(ctx) > -1')
    lines.append('    return made_conditional')
    lines.append('CONDITIONALS = []')
    for index in range(conditional_count):
        shape = CONDITIONAL_SHAPES[index % len(CONDITIONAL_SHAPES)]
        if shape == 'attribute':
            lines.append(f'{label}_apps_{index} = ("app{index}", "other{index % 7}")')
            source = f'lambda ctx: ctx.wm_class in {label}_apps_{index} and not ctx.capslock_on'
        elif shape == 'helper_call':
            target = function_name(label, rng.randrange(function_count))
            source = f'lambda ctx: {target}(ctx) > {index % 4} and re.search("x", ctx.wm_name)'
        elif shape == 'nested_lambda':
            source = f'lambda ctx: any(map(lambda part: part in ctx.wm_name, {label}_parts))'
        else:
            flag = runtime_flags[rng.randrange(len(runtime_flags))]
            source = f'lambda ctx: {flag} and ctx.wm_class != "x{index}"'
        lines.append(f'CONDITIONALS.append(("{shape} {index}", {source}))')
    # Irregular ones, after the regular ones, a shared-code closure repeated after a gap
    lines += [
        f'CONDITIONALS.append(("factory firefox", {label}_make_conditional("firefox")))',
        f'CONDITIONALS.append(("missing", lambda ctx: {label}_never_defined(ctx) or ctx.wm_name))',
        f'CONDITIONALS.append(("pick first", {label}_pick_first))',
        f'CONDITIONALS.append(("factory kate", {label}_make_conditional("kate")))',
        f'CONDITIONALS.append(("instance", {label}_Matcher()))',
        f'CONDITIONALS.append(("two missing", lambda ctx: zeta_{label}_gone or alpha_{label}_gone))',
        f'CONDITIONALS.append(("foreign flag", lambda ctx: {runtime_flag_name(foreign_label, 1)}))',
        'CONDITIONALS.append(("none", None))',
        'CONDITIONALS.append(("builtins only", lambda ctx: len(ctx.wm_class) > 0 and isinstance(ctx, object)))',
        f'CONDITIONALS.append(("factory konsole", {label}_make_conditional("konsole")))',
    ]
    namespace = {'__name__': f'generated_{label}'}
    exec(compile('\n'.join(lines) + '\n', f'<generated {label}>', 'exec'), namespace)
    items = [(KINDS[index % len(KINDS)], f'{label} {text}', conditional)
             for index, (text, conditional) in enumerate(namespace.pop('CONDITIONALS'))]
    return namespace, items


def interleaved_items(function_count, conditional_count, seed):
    """Items of two namespaces, in an irregular interleaving."""
    _, first_items = build_config('north', function_count, conditional_count, seed, 'south')
    _, second_items = build_config('south', function_count + 2, conditional_count // 2 + 1,
                                    seed + 7, 'north')
    items = first_items + second_items
    random.Random(seed).shuffle(items)
    return items


SIZES = ((3, 4), (9, 17), (19, 41))


# ─── helpers ─────────────────────────────────────────────────────────────────

class Recorder:
    """Stands in for report_failure(): records what the check hands it, then reports."""

    def __init__(self, real_report):
        self.real_report = real_report
        self.reports = []

    def __call__(self, kind, name, exc, conditional=None, where=''):
        self.reports.append((kind, name, getattr(exc, 'name', None), str(exc), where))
        self.real_report(kind, name, exc, conditional=conditional, where=where)


def run_check(monkeypatch, items):
    log_lines = []
    monkeypatch.setattr(guard, 'error', lambda *a, **kw: log_lines.append(' '.join(map(str, a))))
    monkeypatch.setattr(guard, 'warn', lambda *a, **kw: log_lines.append(' '.join(map(str, a))))
    recorder = Recorder(guard.report_failure)
    monkeypatch.setattr(guard, 'report_failure', recorder)
    guard.reset_broken_conditionals()
    try:
        flagged = guard.check_conditional_names(items)
    finally:
        guard.reset_broken_conditionals()
    return flagged, recorder.reports, log_lines


# ─── tests ───────────────────────────────────────────────────────────────────

def test_findings_equal_the_old_algorithm(monkeypatch):
    for function_count, conditional_count in SIZES:
        items = interleaved_items(function_count, conditional_count, seed=function_count * 101)
        expected = reference_reports(items)
        flagged, reports, _ = run_check(monkeypatch, items)
        assert reports == expected, (function_count, conditional_count)
        assert flagged == len(expected)
        # Two namespaces, each with a missing name, two missing names and the other's run-time flag
        assert flagged == 6, (function_count, conditional_count, reports)


def test_find_missing_names_alone_equals_the_old_algorithm():
    items = interleaved_items(5, 9, seed=5)
    for kind, name, conditional in items:
        assert guard.find_missing_names(conditional) == reference_find_missing_names(conditional), name
        assert guard.find_missing_names(conditional, 'not a pass') == \
            reference_find_missing_names(conditional), name


def test_per_namespace_work_runs_once_per_pass(monkeypatch):
    items = interleaved_items(11, 23, seed=9)
    healthy_items = [item for item in items if not reference_find_missing_names(item[2])]
    namespaces_seen = []
    real_runtime = guard._runtime_defined_globals
    walked = []
    real_names_in_code = guard._names_in_code

    def counting_runtime(namespace, *args, **kwargs):
        namespaces_seen.append(namespace)
        return real_runtime(namespace, *args, **kwargs)

    def recording_names_in_code(code, ops):
        walked.append((code, ops))
        return real_names_in_code(code, ops)

    monkeypatch.setattr(guard, '_runtime_defined_globals', counting_runtime)
    monkeypatch.setattr(guard, '_names_in_code', recording_names_in_code)

    flagged, _, _ = run_check(monkeypatch, healthy_items)
    assert flagged == 0
    assert len(namespaces_seen) == 2
    assert namespaces_seen[0] is not namespaces_seen[1]

    # With reports in the pass, each namespace is looked at again after each report (the error
    # handler may have changed it), but no function is disassembled twice for the same purpose
    namespaces_seen.clear()
    walked.clear()
    flagged, _, _ = run_check(monkeypatch, items)
    assert flagged == 6
    assert len(namespaces_seen) <= 2 * (1 + flagged)
    for position, (code, ops) in enumerate(walked):
        for other_code, other_ops in walked[position + 1:]:
            assert not (other_code is code and other_ops == ops), code.co_name


def test_missing_and_runtime_names_reported_as_before(monkeypatch):
    namespace = {'__name__': 'small_config', 'present_value': 3}
    exec(compile(
        'def set_flags(ctx):\n'
        '    global flag_from_function\n'
        '    flag_from_function = True\n'
        '    def deeper():\n'
        '        global flag_from_nested\n'
        '        flag_from_nested = 1\n'
        '    deeper()\n'
        'flag_reader = lambda ctx: flag_from_function and flag_from_nested and present_value\n'
        'one_missing = lambda ctx: flag_from_function and hoist_gone(ctx)\n'
        'two_missing = lambda ctx: zulu_gone or present_value or alpha_gone\n',
        '<small config>', 'exec'), namespace)
    items = [
        ('keymap', 'reads run-time flags', namespace['flag_reader']),
        ('modmap', 'one missing', namespace['one_missing']),
        ('timeout rule', 'unconditional', None),
        ('keymap', 'two missing', namespace['two_missing']),
    ]
    flagged, reports, log_lines = run_check(monkeypatch, items)
    assert flagged == 2
    assert reports == [
        ('modmap', 'one missing', 'hoist_gone', "name 'hoist_gone' is not defined",
         'found at config load'),
        ('keymap', 'two missing', 'alpha_gone', "name 'alpha_gone' is not defined",
         "found at config load (also missing: 'zulu_gone')"),
    ]
    assert log_lines[0] == ("CONDITIONAL ERROR: modmap 'one missing' (found at config load) raised "
                            "NameError: name 'hoist_gone' is not defined.")
    assert log_lines[-1] == ('CONDITIONAL ERROR: 2 conditional(s) reference undefined names and '
                             'will never match. Fix the config to restore them.')


def test_handler_adding_a_function_during_the_pass_is_honoured(monkeypatch):
    namespace = {'__name__': 'handler_config'}
    exec(compile(
        'early_broken = lambda ctx: hoist_gone\n'
        'late_reader = lambda ctx: flag_from_handler\n',
        '<handler config>', 'exec'), namespace)

    def handler(kind, name, exc):
        exec(compile('def added_by_handler():\n'
                     '    global flag_from_handler\n'
                     '    flag_from_handler = 1\n', '<added>', 'exec'), namespace)

    items = [('keymap', 'early broken', namespace['early_broken']),
             ('keymap', 'late reader', namespace['late_reader'])]
    guard.set_error_handler(handler)
    try:
        flagged, reports, _ = run_check(monkeypatch, items)
    finally:
        guard.set_error_handler(None)
    assert 'added_by_handler' in namespace
    assert flagged == 1
    assert [report[1] for report in reports] == ['early broken']


def test_empty_namespace_and_no_conditionals(monkeypatch):
    empty_namespace = {}
    uses_builtins = types.FunctionType((lambda ctx: len(ctx)).__code__, empty_namespace)
    names_missing = types.FunctionType((lambda ctx: gone_value(ctx)).__code__, empty_namespace)  # noqa: F821
    assert guard.find_missing_names(uses_builtins) == []
    assert guard.find_missing_names(names_missing) == ['gone_value']
    flagged, reports, _ = run_check(monkeypatch, [('keymap', 'builtins', uses_builtins),
                                                  ('keymap', 'missing', names_missing)])
    assert flagged == 1 and reports[0][2] == 'gone_value'

    flagged, reports, log_lines = run_check(monkeypatch, [])
    assert (flagged, reports, log_lines) == (0, [], [])
    flagged, reports, log_lines = run_check(monkeypatch, [('keymap', 'none', None),
                                                          ('modmap', 'builtin', len)])
    assert (flagged, reports, log_lines) == (0, [], [])


if __name__ == '__main__':
    import pytest
    sys.exit(pytest.main([__file__, '-q', '-p', 'no:cacheprovider']))


# End of file #
