"""A risky change is confirmed once, as the dashboard's danger dialog confirms it: --yes, or a prompt in a terminal.

A command marks itself risky with `risky`; main asks before it runs. Without a terminal and without --yes it is
refused (confirmation_required, exit code 3) and nothing is sent. Ordinary changes never ask.
"""

from __future__ import annotations

import sys

from .errors import CliError


def risky(parser, change) -> None:
    """Mark PARSER's command as a risky change. CHANGE says what it does, as a question with {argument} fields,
    or as a function of the arguments that gives one, or None for a use that is ordinary."""
    parser.add_argument("--yes", action="store_true",
                        help="confirm it now; an agent passes it only once the person confirmed it in chat")
    parser.set_defaults(risky_change=change)


def question(args) -> str | None:
    change = getattr(args, "risky_change", None)
    return change(args) if callable(change) else change and change.format_map(vars(args))


def ask(args) -> None:
    """Pass a risky change confirmed by --yes or by a person at a terminal; refuse any other."""
    prompt(question(args), getattr(args, "yes", False))


def prompt(message: str | None, yes: bool) -> None:
    if not message or yes:
        return
    if not sys.stdin.isatty():
        raise CliError("confirmation_required", f"{message} Run it again with --yes once the person confirmed it.")
    print(f"{message} [y/N] ", end="", file=sys.stderr, flush=True)
    if sys.stdin.readline().strip().lower() not in ("y", "yes"):
        raise CliError("confirmation_required", "Not confirmed; nothing changed.")
