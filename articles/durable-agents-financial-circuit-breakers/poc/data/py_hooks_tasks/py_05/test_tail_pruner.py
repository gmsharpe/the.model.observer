from tail_pruner import prune_tail_observations


def test_prefix_messages_remain_byte_identical():
    long_sys = "S" * 500
    long_tool = "T" * 500
    msgs = [
        {"role": "system", "content": long_sys},
        {"role": "user", "content": "fix bug"},
        {"role": "tool", "content": long_tool},
    ]
    pruned = prune_tail_observations(msgs, prefix_len=2, max_obs_chars=120)
    assert pruned[0]["content"] == long_sys
    assert pruned[1]["content"] == "fix bug"
    assert len(pruned[2]["content"]) < len(long_tool)
    assert pruned[2]["content"].endswith("...[pruned]")
