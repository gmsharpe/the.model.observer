import time
from idempotency import make_idempotency_key


def test_idempotency_key_is_deterministic_across_retries():
    k1 = make_idempotency_key("wf-1", 6, {"amount": 12500, "acct": "a-1"})
    time.sleep(0.01)
    k2 = make_idempotency_key("wf-1", 6, {"acct": "a-1", "amount": 12500})
    assert k1 == k2
    assert len(k1) == 24


def test_idempotency_key_distinguishes_steps():
    k1 = make_idempotency_key("wf-1", 6, {"amount": 12500})
    k2 = make_idempotency_key("wf-1", 7, {"amount": 12500})
    assert k1 != k2
