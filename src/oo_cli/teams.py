"""`oo teams`: teams, the people in them and the permissions they give.

A team holds API permissions as a person does (`oo permissions add --team`),
and every person in it who is not an administrator holds them too, while in
it. These commands call the /api/v1/teams routes and print their JSON.
"""

from __future__ import annotations

from urllib.parse import quote

from . import confirm, transport
from .api_access import Client
from .errors import CliError


def add_parsers(groups, connection) -> None:
    teams = groups.add_parser("teams", parents=[connection], help="teams, who is in them and the permissions they give",
                              description=(
        "Teams are the departments people are in. A team holds API permissions, given and removed with "
        "oo permissions add|list|remove --team, and each person in it who is not an administrator holds them "
        "while in it: a new person in the team has them from their first sign-in, and someone who leaves loses "
        "them. A team's deny wins over a person's own allow. An administrator holds everything by their role, so "
        "a team neither adds to nor limits one.\n\n"
        "Reading teams takes people.read; creating, renaming and removing one take access.manage. Putting a person "
        "in a team or taking them out changes the person, which needs unrestricted credentials (an administrator's "
        "own key, or Clem for the administrator who asked). oo people invite --team puts someone in a team from "
        "the moment they register."), epilog=(
        "examples:\n"
        "  oo teams list\n"
        "  oo teams create Sales\n"
        "  oo permissions add --team Sales --access chat --agents nova\n"
        "  oo teams join Sales PERSON_ID\n"
        "  oo teams show Sales\n"
        "  oo teams leave PERSON_ID"))
    commands = teams.add_subparsers(dest="teams_command")
    commands.add_parser("list", parents=[connection], help="every team, with how many people, invitations and permissions")
    show = commands.add_parser("show", parents=[connection], help="one team: its people and pending invitations")
    show.add_argument("team", metavar="TEAM", help="the team's name or ID")
    create = commands.add_parser("create", parents=[connection], help="add a team; it gives nothing until it has permissions")
    create.add_argument("name", metavar="NAME", help="its name, unique here ignoring case")
    rename = commands.add_parser("rename", parents=[connection], help="rename a team, keeping its people and permissions")
    rename.add_argument("team", metavar="TEAM", help="the team's name or ID")
    rename.add_argument("name", metavar="NAME", help="its new name")
    remove = commands.add_parser("remove", parents=[connection],
                                 help="remove a team nobody is in, with its permissions",
                                 description=("Remove a team, and its permissions with it. It is refused while anyone "
                                              "is in it or a pending invitation names it (team_in_use)."))
    remove.add_argument("team", metavar="TEAM", help="the team's name or ID")
    confirm.risky(remove, "Remove the team {team}, with its permissions?")
    join = commands.add_parser("join", parents=[connection], help="put a person in a team, giving them its permissions",
                               description=("Put a person in a team, out of any other: they hold its permissions, and "
                                            "lose those of the team they leave. It calls PATCH "
                                            "/api/v1/employees/PERSON_ID."))
    join.add_argument("team", metavar="TEAM", help="the team's name or ID")
    join.add_argument("person", metavar="PERSON_ID", help="the person's ID (employeeId in oo people list)")
    leave = commands.add_parser("leave", parents=[connection], help="take a person out of their team, and its permissions")
    leave.add_argument("person", metavar="PERSON_ID", help="the person's ID (employeeId in oo people list)")


def run(args, credential) -> int:
    def request(method: str, path: str, body: dict | None = None) -> int:
        return transport.run_request(transport.Request(method=method, path="/api/v1" + path, json_value=body,
                                                       base_url=credential.origin, token=credential.token))

    command = args.teams_command
    if command == "list":
        return request("GET", "/teams")
    if command == "create":
        return request("POST", "/teams", {"name": args.name})
    if command == "leave":
        return request("PATCH", f"/employees/{quote(args.person, safe='')}", {"team_id": None})
    team = team_id(Client(credential), args.team, managing=command in {"rename", "remove"})
    if command == "join":
        return request("PATCH", f"/employees/{quote(args.person, safe='')}", {"team_id": team})
    path = f"/teams/{quote(team, safe='')}"
    if command == "show":
        return request("GET", path)
    if command == "rename":
        return request("PATCH", path, {"name": args.name})
    return request("DELETE", path)


def team_id(client: Client, value: str, managing: bool = False) -> str:
    """A team's ID, from its ID or its name ignoring case. Renaming or removing one (`managing`) takes
    access.manage alone, so it finds the team among the principals that reads, not the teams list (people.read)."""
    if managing:
        teams = [{"id": item.get("id"), "name": item.get("display_name")}
                 for item in client.call("GET", "/auth/principals").get("principals", []) if item.get("kind") == "team"]
    else:
        teams = client.call("GET", "/teams").get("teams", [])
    found = [team for team in teams if team.get("id") == value] or \
        [team for team in teams if str(team.get("name", "")).casefold() == value.casefold()]
    if not found:
        raise CliError("team_not_found", "No team has that name or ID; see oo teams list.")
    return found[0]["id"]
