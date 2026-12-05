# -*- coding: utf-8 -*-
import pytest

pytest.importorskip("interception")


def test_interception_python_api_surface():
    from interception import key_down, key_up, auto_capture_devices, beziercurve
    from interception._keycodes import get_key_information

    assert callable(key_down)
    assert callable(key_up)
    assert callable(auto_capture_devices)
    assert hasattr(beziercurve, "BezierCurveParams")
    assert callable(get_key_information)