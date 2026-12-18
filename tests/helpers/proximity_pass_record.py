"""The proximity pass vectors' recorder
(tests/fixtures/proximity_pass_vectors.json.gz).

``python -m tests.helpers.proximity_pass_record --record`` runs
tests/unit/test_proximity_pass_vectors.py under
``contract_vectors.RECORD_ENV`` (every stream written from LIVE, the only
recorder left since the frozen oracle retired), then replays the whole
file; without ``--record`` it only replays. A re-record moves the contract
to whatever live does today: Mark's ruling first, every time.

Its own module because the harness (tests/helpers/proximity_pass_diff.py)
imports the engine at module level, which only a pytest run can.
"""
import sys

from tests.helpers import contract_vectors as cv

if __name__ == "__main__":
    sys.exit(cv.run_recorder("tests/unit/test_proximity_pass_vectors.py",
                             "proximity_pass_vectors.json.gz"))
