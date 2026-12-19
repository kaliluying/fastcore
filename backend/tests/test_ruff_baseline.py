import collections

from scripts.check_ruff_baseline import new_errors


def test_ruff_baseline_rejects_added_occurrences_but_allows_known_ones() -> None:
    known = "app/example.py|G004|logger.info(f'known {value}')"
    added = "app/example.py|G004|logger.warning(f'new {value}')"

    assert new_errors(collections.Counter({known: 1, added: 1}), collections.Counter({known: 1})) == {
        added: 1
    }
