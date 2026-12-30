"""oo vm firewall: a service VM's own inbound rules, beside OpenOrange's own access (hosts.service-firewall).

The rules come from a Compute read now (hosts.compute, hosts.read). A change sends the VM's rules whole, which
OpenOrange checks and applies to the VM's firewall, under hosts.manage and jobs.create, confirmed first.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from . import confirm, jobs
from .errors import CliError

# What --from anyone means: every IPv4 and IPv6 address.
ANYONE = ["0.0.0.0/0", "::/0"]
ABOUT = ("A service VM's own firewall rules: which addresses reach which of its ports, beside OpenOrange's own access, "
         "which they can't take away. Outbound traffic doesn't change. A change takes hosts.manage and jobs.create, as "
         "on the Servers page, and is confirmed first; it ends once the VM's firewall has the rules. On a free trial a "
         "VM opens no ports. Rules are numbered as oo vm firewall list shows them.")
EXAMPLES = ("examples:\n  oo vm firewall list web-1\n  oo vm firewall allow web-1 --port 22 --from 203.0.113.0/24 --description Office\n"
            "  oo vm firewall allow web-1 --port 8000-8100 --from anyone\n"
            "  oo vm firewall allow web-1 --protocol udp --port 51820 --from anyone --description WireGuard\n"
            "  oo vm firewall remove web-1 2\n  oo vm firewall set web-1 --file rules.json")


def add_parser(commands, connection, wait_options) -> None:
    firewall = commands.add_parser("firewall", parents=[connection], help="a service VM's own inbound firewall rules",
                                   description=ABOUT, epilog=EXAMPLES)
    actions = firewall.add_subparsers(dest="firewall_command")

    def action(name: str, about: str):
        command = actions.add_parser(name, parents=[connection], help=about, description=about)
        command.add_argument("name", help="the service VM's name")
        command.add_argument("--no-wait", action="store_true", help="print the accepted job instead of following it")
        wait_options(command)
        return command

    action("list", "the VM's rules, numbered, from a new read of the Servers page's machine list; firewallSupported "
                   "says whether the VM takes them, firewallUnsupportedReason why not, firewallJob is the last change, "
                   "which may have failed, and firewallApplied says whether the VM has them")
    allow = action("allow", "add a rule that lets addresses reach a port of the VM")
    allow.add_argument("--protocol", choices=("tcp", "udp", "icmp"), default="tcp", help="tcp (the default), udp or icmp")
    allow.add_argument("--port", help="one port, or a range such as 8000-8100; icmp takes none")
    allow.add_argument("--from", dest="sources", action="append", required=True, metavar="ADDRESS",
                       help="an IPv4 or IPv6 address or network, such as 203.0.113.0/24, or anyone; repeat for more")
    allow.add_argument("--description", help="what it is for, in one line")
    confirm.risky(allow, lambda args: f"Let {who(_sources(args.sources))} reach {args.protocol}"
                                      f"{' ' + args.port if args.port else ''} on {args.name}?")
    remove = action("remove", "remove a rule, by its number in oo vm firewall list")
    remove.add_argument("rule", type=int, metavar="NUMBER", help="the rule's number")
    confirm.risky(remove, "Remove rule {rule} of {name}? Its addresses can't start connections there any more, unless "
                          "another rule lets them.")
    replace = action("set", "replace every rule with a JSON list of rules, as hosts.service-firewall takes them; [] removes "
                            "them all")
    replace.add_argument("--file", required=True, metavar="FILE|-", help="the JSON list, or - for standard input")
    confirm.risky(replace, "Replace every firewall rule of {name} with the rules in {file}?")


def who(sources: list) -> str:
    """The addresses a rule lets in, as a person reads them: anyone (both halves; ::/0 alone admits only IPv6), or the list."""
    return "anyone" if set(sources) == set(ANYONE) else ", ".join(str(source) for source in sources)


def run(args, credential) -> int:
    action = args.firewall_command
    # A change to the rules just read names them, so OpenOrange refuses it once someone changed them since; set
    # replaces them whatever they are.
    expected = {}
    if action == "set":
        rules = _rules_file(args.file)
    else:
        vm = _service_vm(args, credential)
        rules = [rule for rule in vm.get("firewallRules") or [] if isinstance(rule, dict)]
        if isinstance(vm.get("firewallDigest"), str):
            expected = {"expectedDigest": vm["firewallDigest"]}
        if action == "list":
            print(json.dumps({"name": args.name, "firewallSupported": vm.get("firewallSupported") is True,
                              "firewallUnsupportedReason": vm.get("firewallUnsupportedReason"),
                              "firewallRules": [{"number": number, **rule} for number, rule in enumerate(rules, 1)],
                              "firewallJob": vm.get("firewallJob"), "firewallApplied": vm.get("firewallApplied")}))
            return 0
        if action == "allow":
            rules = [*rules, _allowed(args)]
        elif 1 <= args.rule <= len(rules):
            del rules[args.rule - 1]
        elif not rules:
            raise CliError("invalid_arguments", f"{args.name} has no rules to remove.")
        else:
            count = "1 rule" if len(rules) == 1 else f"{len(rules)} rules"
            raise CliError("invalid_arguments", f"{args.name} has {count}; give a number from oo vm firewall list.")
    return jobs.finish(args, credential, jobs.submit(credential, "hosts.service-firewall",
                                                     {"name": args.name, "firewallRules": rules, **expected}))


def _allowed(args) -> dict:
    if (args.protocol == "icmp") != (args.port is None):
        raise CliError("invalid_arguments", "--port goes with tcp and udp, and icmp takes none.")
    return {"protocol": args.protocol, **({"port": args.port} if args.port else {}), "sources": _sources(args.sources),
            **({"description": args.description.strip()} if args.description and args.description.strip() else {})}


def _sources(given: list[str]) -> list[str]:
    """--from's addresses in the order given, once each; anyone is every IPv4 and IPv6 address."""
    sources: list[str] = []
    for source in given:
        for item in (ANYONE if source.strip().lower() == "anyone" else [source.strip()]):
            if item not in sources:
                sources.append(item)
    return sources


def _rules_file(source: str) -> list:
    try:
        text = sys.stdin.read(65537) if source == "-" else Path(source).read_text(encoding="utf-8")
        rules = json.loads(text)
    except (OSError, UnicodeError, ValueError):
        raise CliError("invalid_arguments", "--file takes a readable JSON list of rules.") from None
    if not isinstance(rules, list) or not all(isinstance(rule, dict) for rule in rules):
        raise CliError("invalid_arguments", "--file takes a JSON list of rules, such as "
                                            '[{"protocol": "tcp", "port": "22", "sources": ["203.0.113.0/24"]}].')
    return rules


def _service_vm(args, credential) -> dict:
    """The service VM as a Compute read now lists it: a change starts from the rules it has, not an older read's."""
    submitted = jobs.submit(credential, "hosts.compute", {})
    job = jobs.poll(credential, submitted["job"]["id"], args.timeout, args.interval).get("job") or {}
    if job.get("status") != "succeeded":
        raise CliError("vm_inventory_unavailable", "The Servers page's machine list couldn't be read now; try again.",
                       job=job.get("id"))
    for resource in ((job.get("result") or {}).get("inventory") or {}).get("resources") or []:
        if isinstance(resource, dict) and resource.get("kind") == "service" and resource.get("name") == args.name:
            return resource
    raise CliError("service_vm_not_found", f"No service VM is named {args.name}; oo vm inventory lists them.")
