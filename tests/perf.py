import os
import sys

# This tree's src and the tests' lib, wherever perf.py is run from
_TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(_TESTS), 'src'))
sys.path.insert(0, _TESTS)

import time

from evdev import InputEvent
from evdev.ecodes import EV_KEY, EV_REL
from lib import host_isolation
from lib.xorg_mock import set_window

from xwaykeyz import transform
from xwaykeyz.config_api import *
from xwaykeyz.models.action import Action
from xwaykeyz.models.key import Key

# from lib.uinput_stub import UInputStub
from xwaykeyz.output import setup_uinput
from xwaykeyz.transform import boot_config, on_event, reset_transform

# The window set with set_window(), never the display or input devices of this machine
host_isolation.install()

CONFIG_HEADER = b"""
import re
#from keyszer.config_api import *
"""

class UInputStub:
    def __init__(self):
        self.queue = []

    def syn(self):
        pass
        # self.write(EV_SYN,0,0)

    def write_event(self, event):
        pass
        # self.write(event.type, event.code, event.value)

    def write(self, type, code, value):
        pass
        # self.queue.append((type, code, value))

    def keys(self):
        return [(x[2], x[1]) for x in self.queue if x[0] == EV_KEY]

    def close(self):
        pass # NOP

def eval_config(path):
    with open(path, "rb") as file:
        config_code = CONFIG_HEADER + file.read()
        exec(compile(config_code, path, 'exec'), globals())  # nosec

def setup():
    global _out
    _out = UInputStub()
    setup_uinput(_out)
    reset_configuration()

def test_typing():
    set_window("Sublime_text")
    REPEAT = 10
    keys = "QWERTYUIOPASDFGHJKLZXCVBNM"
    keys = [getattr(Key, key) for key in keys]
    bunch = keys * 100
    start = time.time()
    press = InputEvent(0,0,EV_KEY,0,Action.PRESS)
    release = InputEvent(0,0,EV_KEY,0,Action.RELEASE)
    for n in range(1, REPEAT):
        for key in bunch:
            press.code = key
            on_event(press, "fake")
            release.code = key
            on_event(release, "fake")
    finish = time.time()
    diff = finish - start
    # print(diff)
    print("[A-Z] keys", len(bunch) * REPEAT / diff, "/s")
    print(round(diff/ (len(bunch) * REPEAT)*1000*1000,3), "us per key")

def test_non_keys():
    REPEAT = 1000000
    start = time.time()
    event = InputEvent(0,0,0,0,0)
    for n in range(1, REPEAT):
        event.type = EV_REL
        event.code = 2
        event.value = n
        on_event(event, "fake")
    finish = time.time()
    diff = finish - start
    # print(diff)
    print("non-key events", REPEAT / diff, "/s")
    print(round(diff/ REPEAT*1000*1000,3), "us per non-key")


def main():
    setup()
    reset_transform()

    eval_config("./tests/fixtures/kinto.cfg")
    boot_config()
    print("keymaps", len(transform._KEYMAPS))

    test_non_keys()
    test_typing()



main()
