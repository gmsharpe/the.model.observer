from loop_guard import LoopGuard


def test_distinct_calls_do_not_trip_loop_guard():
    guard = LoopGuard(max_repeats=3)
    for sig in ["read_a", "read_b", "patch_c", "pytest_d", "summary_e"]:
        assert guard.record_and_check(sig) is False


def test_repeated_signature_trips_on_third_repeat():
    guard = LoopGuard(max_repeats=3)
    assert guard.record_and_check("mcp_sync:t42") is False
    assert guard.record_and_check("mcp_sync:t42") is False
    assert guard.record_and_check("mcp_sync:t42") is True
