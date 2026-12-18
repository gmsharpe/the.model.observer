class LoopGuard:
    def __init__(self, max_repeats: int = 3):
        self.max_repeats = max_repeats
        self.history: list[str] = []

    def record_and_check(self, sig: str) -> bool:
        # Bug: trips on total history length even for distinct healthy tool calls
        self.history.append(sig)
        return len(self.history) > self.max_repeats
