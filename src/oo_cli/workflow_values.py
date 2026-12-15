"""Workflow expressions. Values are data, never Python or shell source."""

from __future__ import annotations

from dataclasses import dataclass
import json
import re
from string import Formatter


EXPRESSION = re.compile(r"\$\{\{(.*?)\}\}", re.DOTALL)
TOKEN = re.compile(r"\s*(\|\||&&|==|!=|[!(),.]|'(?:[^']|'')*'|-?\d+(?:\.\d+)?|[A-Za-z_][\w-]*|\*)")
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*\Z")
UNKNOWN = "__oo_workflow_unknown__"


def string(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, allow_nan=False)


def field(value, path):
    for i, key in enumerate(path):
        if value == UNKNOWN:
            return UNKNOWN
        if key == "*" and isinstance(value, list):
            return [field(item, path[i + 1:]) for item in value]
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def format_values(pattern, *values):
    # Positional values only. Python format field traversal and format specs aren't part of this grammar.
    if any(field is not None and (not field.isdecimal() or spec or conversion)
           for _, field, spec, conversion in Formatter().parse(pattern)):
        raise ValueError("format() needs placeholders like {0}")
    return pattern.format(*values)


FUNCTIONS = {"contains": lambda values, item: item in (values or ()),
             "join": lambda values, sep: sep.join(values), "format": format_values, "json": json.dumps}


@dataclass(frozen=True)
class Expression:
    op: str
    data: object

    def refs(self):
        if self.op == "ref":
            yield self.data
        elif isinstance(self.data, tuple):
            for child in self.data:
                yield from child.refs()

    def evaluate(self, context):
        match self.op:
            case "ref":
                return field(context, self.data)
            case "literal":
                return self.data
            case "!":
                value = self.data[0].evaluate(context)
                return UNKNOWN if value == UNKNOWN else not value
            case "||" | "&&":
                left, right = self.data
                value = left.evaluate(context)
                if value == UNKNOWN:
                    return UNKNOWN
                return right.evaluate(context) if bool(value) == (self.op == "&&") else value
            case _:
                values = [child.evaluate(context) for child in self.data]
                if any(value == UNKNOWN for value in values):
                    return UNKNOWN
                if self.op == "==":
                    return values[0] == values[1]
                if self.op == "!=":
                    return values[0] != values[1]
                return FUNCTIONS[self.op](*values)


def parse(source: str) -> Expression:
    tokens = []
    source = source.strip()
    position = 0
    while position < len(source):
        token = TOKEN.match(source, position)
        if not token:
            raise ValueError("invalid workflow expression")
        tokens.append(token[1])
        position = token.end()
    i = 0

    def peek():
        return tokens[i] if i < len(tokens) else None

    def take(expected=None):
        nonlocal i
        token = peek()
        if token is None or expected is not None and expected != token:
            raise ValueError("incomplete workflow expression")
        i += 1
        return token

    def term():
        token = take()
        if token == "!":
            return Expression(token, (term(),))
        if token == "(":
            value = binary(0)
            take(")")
            return value
        if token.startswith("'"):
            return Expression("literal", token[1:-1].replace("''", "'"))
        if token in {"true", "false", "null"} or re.fullmatch(r"-?\d+(?:\.\d+)?", token):
            return Expression("literal", json.loads(token))
        if not NAME.fullmatch(token):
            raise ValueError("expected a value in workflow expression")
        if peek() == "(":
            if token not in FUNCTIONS:
                raise ValueError("unknown workflow function")
            take("(")
            args = [binary(0)]
            while peek() == ",":
                take(",")
                args.append(binary(0))
            take(")")
            if (token in {"contains", "join"} and len(args) != 2 or token == "json" and len(args) != 1):
                raise ValueError("incorrect number of workflow function arguments")
            return Expression(token, tuple(args))
        path = [token]
        while peek() == ".":
            take(".")
            name = take()
            if name != "*" and not NAME.fullmatch(name):
                raise ValueError("invalid workflow field")
            path.append(name)
        return Expression("ref", tuple(path))

    precedence = {"||": 1, "&&": 2, "==": 3, "!=": 3}

    def binary(level):
        left = term()
        while precedence.get(peek(), 0) > level:
            op = take()
            left = Expression(op, (left, binary(precedence[op])))
        return left

    value = binary(0)
    if peek() is not None:
        raise ValueError("unexpected token in workflow expression")
    return value


def expressions(value):
    if isinstance(value, str):
        for match in EXPRESSION.finditer(value):
            yield parse(match[1])
        if "${{" in EXPRESSION.sub("", value):
            raise ValueError("unclosed workflow expression")
    elif isinstance(value, list):
        for item in value:
            yield from expressions(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from expressions(item)


def render(value, context):
    if isinstance(value, str):
        match = EXPRESSION.match(value)
        if match and match.end() == len(value):
            return parse(match[1]).evaluate(context)
        return EXPRESSION.sub(lambda match: string(parse(match[1]).evaluate(context)), value)
    if isinstance(value, list):
        return [render(item, context) for item in value]
    if isinstance(value, dict):
        return {key: render(item, context) for key, item in value.items()}
    return value
