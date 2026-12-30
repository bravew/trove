"""Split the suite across CI runners: TROVE_TEST_SHARD=2/3 runs the second of three parts."""

import os

import pytest


def pytest_collection_modifyitems(config, items):
    shard = os.environ.get("TROVE_TEST_SHARD")
    if not shard:
        return
    try:
        index, total = (int(part) for part in shard.split("/"))
    except ValueError:
        index = total = 0
    if not 1 <= index <= total:
        raise pytest.UsageError(f"TROVE_TEST_SHARD must look like 1/3, not {shard!r}")
    config.hook.pytest_deselected(items=[item for position, item in enumerate(items) if position % total != index - 1])
    items[:] = items[index - 1 :: total]
