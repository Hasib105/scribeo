"""The last check before a diagram is drawn: is all of it on screen?"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import pytest

manim = pytest.importorskip("manim")

import manim_engine as me  # noqa: E402


def _box(x0, y0, x1, y1):
    r = manim.Rectangle(width=x1 - x0, height=y1 - y0)
    r.move_to(np.array([(x0 + x1) / 2, (y0 + y1) / 2, 0.0]))
    return r


def test_content_that_fits_is_left_alone():
    a, b = _box(-2, -1, -1, 0), _box(1, 0, 2, 1)
    before = [m.get_center().copy() for m in (a, b)]
    assert me._fit_into_frame([a, b], title_bottom=2.5) is False
    for m, c in zip((a, b), before, strict=True):
        assert np.allclose(m.get_center(), c)


def test_overflowing_content_is_pulled_on_screen_below_the_title():
    fw, fh = me.FRAME_W, me.FRAME_H
    a = _box(-fw / 2 - 2, -fh / 2 - 1, 0, 0)  # off the left and the bottom
    b = _box(0, 0, 2, 3)  # up into the title band
    title_bottom = 2.0
    assert me._fit_into_frame([a, b, None], title_bottom=title_bottom) is True
    for m in (a, b):
        assert m.get_left()[0] >= -fw / 2 - 1e-6
        assert m.get_right()[0] <= fw / 2 + 1e-6
        assert m.get_bottom()[1] >= -fh / 2 - 1e-6
        assert m.get_top()[1] <= title_bottom + 1e-6


def test_a_child_is_moved_once_with_its_parent():
    # Passing a group AND one of its parts must not scale that part twice.
    child = _box(5, 0, 9, 1)
    group = manim.VGroup(_box(-12, 0, -11, 1), child)
    ratio = child.width / group.width
    assert me._fit_into_frame([group, child], title_bottom=None) is True
    assert child.width / group.width == pytest.approx(ratio)
    assert group.get_left()[0] >= -me.FRAME_W / 2 - 1e-6
    assert group.get_right()[0] <= me.FRAME_W / 2 + 1e-6
