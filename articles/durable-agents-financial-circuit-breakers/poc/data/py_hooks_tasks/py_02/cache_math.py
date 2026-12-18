def compute_four_way_cost(
    uncached_in: int,
    cache_read: int,
    cache_write: int,
    output: int,
    in_rate: float = 3.0,
    out_rate: float = 15.0,
) -> float:
    # Bug: treats cache_read and cache_write at 1.0x base input rate
    return ((uncached_in + cache_read + cache_write) / 1_000_000.0) * in_rate + (output / 1_000_000.0) * out_rate
