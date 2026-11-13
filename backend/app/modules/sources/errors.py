class SourceCredentialError(Exception):
    """Safe application codes only; never include tokens or database parameters."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code
