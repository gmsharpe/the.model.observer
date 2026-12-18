import pytest
from cache_math import compute_four_way_cost


def test_four_way_prompt_cache_pricing():
    # 10k uncached ($0.03), 100k cache_read @ 0.10x ($0.03), 40k cache_write @ 1.25x ($0.15), 2k output ($0.03) = $0.24
    cost = compute_four_way_cost(10_000, 100_000, 40_000, 2_000)
    assert cost == pytest.approx(0.24, rel=1e-6)
