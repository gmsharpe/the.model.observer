def billed_actions_for_payload(payload_bytes: int) -> int:
    # Bug: floor division undercounts partial 64 KiB chunks and returns 0 for small payloads
    return payload_bytes // 65536
