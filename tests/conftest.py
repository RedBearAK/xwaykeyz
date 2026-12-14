"""pytest: test the keymapper in this tree, isolated from the display and input devices of the machine running it."""
import os
import sys

# This tree's src first, before anything imports xwaykeyz: an installed copy
# (a regular install, or another venv's site-packages) must not be the one tested
_TREE_SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src')
sys.path.insert(0, _TREE_SRC)

from lib import host_isolation  # noqa: E402

host_isolation.install()
