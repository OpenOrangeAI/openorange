"""Argument types shared by oo commands."""


def bounded_number(low: float, high: float, *, integer: bool = False):
    def parse(value: str):
        result = int(value) if integer else float(value)
        if not low <= result <= high:
            raise ValueError
        return result
    return parse
