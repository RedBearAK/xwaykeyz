"""
Every place in transform.py that writes to the output, classified. A key, a
button or a wheel event that is not a bind's own must go through
_before_foreign_event() first (modifiers held off since a bind ended come
back, the active bind's leftover holders go down). This test walks the
source: a new function that sends to the output, or a new send or hook call
in a listed function, fails it until someone classifies the new site here.
"""
import ast
from pathlib import Path

import xwaykeyz.transform

SOURCE = Path(xwaykeyz.transform.__file__).read_text()

# function: (calls of _output.send*, calls of _before_foreign_event, why)
REVIEWED = {
    "try_replay_cached_repeat": (3, 0, "repeats of an output already sent"),
    "teardown_held_combo":      (1, 0, "a held combo's own release"),
    "_restore_after_bind":      (1, 0, "modifiers only (part of the hook)"),
    "_press_leftover_holders":  (1, 0, "modifiers only (part of the hook)"),
    "_lift_leftover_holders":   (1, 0, "modifiers only"),
    "resume_keys":              (1, 0, "modifiers only"),
    "on_event":                 (2, 1, "wheel events: hooked; motion, other events, repeats "
                                       "passed through as they are"),
    "on_mod_key":               (2, 0, "modifiers only"),
    "on_key":                   (2, 1, "button presses: hooked; releases of keys"),
    "transform_key":            (6, 4, "unmapped keys, the window context error, both escapes: "
                                       "hooked; modifiers before the escaped key, releases "
                                       "while escape_next_combo waits"),
    "_undo_engage":             (1, 0, "modifiers only"),
    "_engage_bind":             (3, 0, "modifiers only"),
    "_end_bind":                (1, 0, "modifiers only"),
    "handle_commands":          (5, 0, "mapped output (combos and keys a keymap sends)"),
}


def output_sites():
    found = {}
    for node in ast.walk(ast.parse(SOURCE)):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        sends = hooks = 0
        for sub in ast.walk(node):
            if not isinstance(sub, ast.Call):
                continue
            func = sub.func
            if (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)
                    and func.value.id == "_output" and func.attr.startswith("send")):
                sends += 1
            elif isinstance(func, ast.Name) and func.id == "_before_foreign_event":
                hooks += 1
        if sends:
            found[node.name] = (sends, hooks)
    return found


def test_every_output_site_is_classified():
    found = output_sites()
    assert found == {name: counts[:2] for name, counts in REVIEWED.items()}


def test_the_hook_is_called_only_from_classified_sites():
    callers = set()
    for node in ast.walk(ast.parse(SOURCE)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for sub in ast.walk(node):
                if (isinstance(sub, ast.Call) and isinstance(sub.func, ast.Name)
                        and sub.func.id == "_before_foreign_event"):
                    callers.add(node.name)
    assert callers == {name for name, counts in REVIEWED.items() if counts[1]}

# End of File #
