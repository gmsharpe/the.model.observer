import hashlib
import json
import time


def make_idempotency_key(workflow_id: str, step: int, payload: dict) -> str:
    # Bug: wall-clock timestamp makes retries generate distinct keys
    raw = json.dumps({"wf": workflow_id, "step": step, "payload": payload, "ts": time.time()}, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:24]
