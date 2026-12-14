"""No test reaches the Jetson.

A job that completes is followed by a look at its tool's dock
(agent.docked_after), which takes a frame from camera 1 with
toolcheck.look. Every test that runs a print to its end would otherwise ask
the real camera, so here the look fails at once, as a camera that is not
there does; a test that wants a frame passes its own ``look``.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import toolcheck  # noqa: E402


@pytest.fixture(autouse=True)
def no_jetson(monkeypatch):
    def look(cfg, say=print, base_path=None):
        raise ConnectionError("no camera in the tests")
    monkeypatch.setattr(toolcheck, "look", look)
