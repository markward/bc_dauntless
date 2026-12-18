"""DAUNTLESS_RENDER_TEST_SWAP parser (test-only scripted mission swaps)."""
from engine import host_loop


def _plan(value):
    return host_loop._test_swap_plan_from_env(
        {"DAUNTLESS_RENDER_TEST_SWAP": value})


def test_valid_plan():
    assert _plan("120:A.B,C.D") == (120, ["A.B", "C.D"])


def test_single_module():
    assert _plan("5:Maelstrom.Episode1.E1M1") == (5, ["Maelstrom.Episode1.E1M1"])


def test_unset_is_none():
    assert host_loop._test_swap_plan_from_env({}) is None


def test_empty_is_none():
    assert _plan("") is None


def test_malformed_frames_is_none(capsys):
    for bad in ("x:A.B", "0:A.B", "-3:A.B", "A.B"):
        assert _plan(bad) is None
    assert capsys.readouterr().err.count("DAUNTLESS_RENDER_TEST_SWAP") == 4


def test_empty_module_list_is_none():
    assert _plan("10:") is None
    assert _plan("10:,") is None
