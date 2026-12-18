"""The native context stack's labels (Stage 8 Task 8.0.1, our design).

``nativectx`` lives in ``native/src/host/native_context.h``; Python reads the
innermost label with ``_dauntless_host.native_context()``. No test-only
binding pushes a label, so the "delivery" push is covered by 8a's quiet-walk
test; here: the stack is empty outside every body, and the header defines
exactly the three labels the Stage 4 exit probe maps.
"""
import re
from pathlib import Path

import _dauntless_host as _h

HEADER = (Path(__file__).resolve().parents[2]
          / "native" / "src" / "host" / "native_context.h")


def test_native_context_is_none_outside_every_body():
    assert _h.native_context() is None


def test_known_labels_are_engine_stand_in_and_delivery():
    src = HEADER.read_text()
    labels = dict(re.findall(
        r'constexpr const char\* (k\w+) = "([^"]+)";', src))
    assert labels == {"kEngine": "engine", "kStandIn": "stand-in",
                      "kDelivery": "delivery"}


def test_exit_probe_maps_the_delivery_label_to_an_allowed_driver():
    probe = (Path(__file__).parent
             / "test_stage4_exit_no_python_ship_pass.py").read_text()
    assert 'DRIVERS[("<native>", "delivery")]' in probe
    assert 'ctx == "delivery"' in probe
