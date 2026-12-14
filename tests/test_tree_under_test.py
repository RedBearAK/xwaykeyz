"""The suite must test the keymapper in this tree, not an installed copy."""
import os

import xwaykeyz
from xwaykeyz import transform


def test_keymapper_is_imported_from_this_tree():
    tree_src = os.path.realpath(os.path.join(os.path.dirname(__file__), os.pardir, 'src'))
    for module in (xwaykeyz, transform):
        module_path = os.path.realpath(module.__file__)
        assert os.path.commonpath([module_path, tree_src]) == tree_src, (
            f"'{module.__name__}' was imported from '{module_path}', not from this tree's '{tree_src}'")
