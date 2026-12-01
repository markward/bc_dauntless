"""Re-reading emitted hardpoint-override source, as a round-trip test needs.

The engine reads overrides from an imported module
(engine.appc.hardpoint_override_writer.read_models); a round-trip test has
only the text `emit` wrote. This executes that text into a throwaway module
and hands it to the engine's own reader, so it adds no logic the engine
runs.
"""
import types

from engine.appc import hardpoint_override_writer as _writer


def read_models_from_source(text) -> dict:
    """read_models, but from emitted source text rather than an already
    imported module -- what a round-trip (save, then re-read) actually has."""
    module = types.ModuleType("_hardpoint_overrides_roundtrip")
    exec(compile(text, "<hardpoint_overrides>", "exec"), module.__dict__)  # noqa: S102
    return _writer.read_models(module)
