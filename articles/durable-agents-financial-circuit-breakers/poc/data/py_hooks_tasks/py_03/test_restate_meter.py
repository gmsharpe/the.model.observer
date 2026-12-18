from restate_meter import billed_actions_for_payload


def test_restate_64kib_action_multiplier():
    assert billed_actions_for_payload(1024) == 1
    assert billed_actions_for_payload(65536) == 1
    assert billed_actions_for_payload(65537) == 2
    assert billed_actions_for_payload(262144) == 4
