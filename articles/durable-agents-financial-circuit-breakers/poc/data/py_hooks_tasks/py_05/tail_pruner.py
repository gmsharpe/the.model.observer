def prune_tail_observations(messages: list[dict], prefix_len: int, max_obs_chars: int = 200) -> list[dict]:
    # Bug: mutates early prefix messages, busting exact-prefix KV cache
    out = []
    for msg in messages:
        m = dict(msg)
        if len(m.get("content", "")) > max_obs_chars:
            m["content"] = m["content"][:max_obs_chars] + "...[pruned]"
        out.append(m)
    return out
