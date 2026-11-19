"""Record the AI row-init vectors (native App layer Stage 9+10,
Task 0, R3; spec docs/superpowers/specs/2026-11-19-native-app-stage9-10-design.md
§9).

Runs ``tests/unit/test_ai_row_init_vectors.py``'s recording test, which
dumps a fresh row of every stock AI / condition class and every row of a
FedAttack and a NonFedAttack build (``tests/helpers/ai_row_dump.py``) into
``tests/fixtures/ai_row_init_vectors.json.gz``, then replays the file.

    uv run python tools/record_ai_row_init_vectors.py            # replay only
    uv run python tools/record_ai_row_init_vectors.py --record   # record

A re-record after Task 0 moves a contract: BLOCKED without Mark's ruling.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.helpers import contract_vectors  # noqa: E402

if __name__ == "__main__":
    sys.exit(contract_vectors.run_recorder(
        "tests/unit/test_ai_row_init_vectors.py", "ai_row_init_vectors.json.gz",
        sys.argv[1:]))
