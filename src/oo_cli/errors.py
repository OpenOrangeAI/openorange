"""Non-sensitive errors shared across credential and command handling."""


class CliError(Exception):
    def __init__(self, code: str, message: str, **details: object) -> None:
        super().__init__(message)
        self.result = {"error": {"code": code, "message": message, **details}}
