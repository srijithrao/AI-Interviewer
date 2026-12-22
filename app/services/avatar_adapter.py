class AvatarAdapter:
    def create_session(self, question: str) -> dict:
        # No provider-specific endpoint is invented. 503 is the safe, explicit fallback.
        raise RuntimeError("Beyond Presence integration requires verified provider credentials and SDK")
