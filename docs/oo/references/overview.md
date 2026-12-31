# OpenOrange at a glance

OpenOrange gives a team a Sunport for its AI assistants and the operating
controls around them: agents, conversations, access, model requests, and usage.
People use a Sunport through its web dashboard; people and agents use its API
through the `oo` CLI. Clem is the Sunport's built-in administration
helper, not the identity of every assistant.

## Finding the right surface

- **Agents** identifies assistants and their runtime, placement, and observed
  configuration. Inventory is a starting point, not proof that an agent replies.
- **Chat** is where a user works with an accessible agent (`oo chat`). Sessions
  and available tools depend on the runtime and the user's access.
- **Coding agents** take work through web chat or `oo agents ask`.
- The **Servers** page lists the Sunport's VMs, creates and removes service VMs,
  powers any of them and gives service VMs their domains (`oo vm`).
- **Environments** are OpenOrange's managed Linux or macOS machines for a task
  (`oo env`), created directly with `environments.create`, within the caps an
  administrator may set. A Sunport can run them in its own Namespace account
  (`oo namespace`).
- **Models** describes served model routes and model activity. An alias in a
  catalog is not proof that a particular agent can use it.
- **Requests** and **Usage/Billing** help explain recorded model activity and
  charges. They are not the same record as an administrative task or CLI audit.
- **Users** and account controls describe Sunport identities and access.
  Seeing an agent in inventory does not itself grant access to its conversations.
- **Settings** holds the Sunport's own choices (`oo sunport`): when
  OpenOrange's updates may install, whether the Sunport matches what
  OpenOrange expects (Managed by OpenOrange), what it shares with OpenOrange,
  how long request text is kept, and whether members sign in with their
  OpenOrange account.
- **Feedback** sends the OpenOrange team a problem report, an idea, a
  question or praise, from the dashboard's **?** menu or with `oo feedback`, and shows
  the team's replies and, on a person's own reports, how the team read them.

Read [the API and oo](api.md) for identity, permissions and jobs, and
`oo <command> --help` for each command.

## Simple view

The dashboard has two looks. Every path in these references is Full view's.
Simple view has a shorter menu and its own names, and each person's browser keeps
the one they chose. In web chat, `viewer_dashboard_view: simple` in a turn's
trusted context says the person has Simple view open: name each step as they
see it.

| Full view | Simple view |
| --- | --- |
| **Overview** | **Home** |
| **Users** | **People** |
| **Billing** | **Balance** |
| The **?** menu, **Feedback** | **Help** |
| **Chat**, **Agents**, **Add agent** | The same names |
| An agent's page › **Channels** › **Connect a channel**, Clem's too | The agent's page › **Where you can reach it** › **Connect a chat app** |
| An agent's instructions | The agent's page › **What it should know** |
| Who may use an agent | The agent's page › **Who can use it** |
| **Approvals** | **Waiting for you**, on **Home** |
| **Booking** | Their booking page, on **Your settings** |
| **Connections**, and **Settings** › **Profile** and **Preferences** | **Your settings**, under their name at the bottom of the menu |

Only Full view has the rest: Secrets, API keys, Explore, Megabrain, Models,
Apps & tools, Servers, Security, Requests, Observability, every other page of
Settings, and an agent's other tabs and settings. **Full view** at the bottom of
Simple view's menu opens it, and **Switch to simple view** in the same place goes
back. Say that before the steps, not after. A trusted context without
`viewer_dashboard_view` means Full view. In a chat app, or with no trusted
context, you don't know which view a person uses: say that a path is Full view's.

## What “private Sunport” means

The Sunport is an application and data boundary, not a promise of offline
inference or zero external data transfer. Model calls and connected tools may
send data to configured providers. Retention, provider routes, administrator
access, and recovery arrangements need evidence from the actual installation.
Do not infer them from the product name or claim a compliance certification.
What the Sunport sends OpenOrange is on Settings › Data sharing
(`oo sunport data-sharing`): exactly what is always sent, and the optional
sharing (diagnostics, investigator access, AI triage of alerts), each off
until an administrator turns it on. OpenOrange refuses those without it.
Automatic key handoff is there too, on until an administrator turns it off.
Who holds the Sunport's keys is on Settings › Privacy (`oo sunport keys`): its
owner can hold them alone, and OpenOrange then deletes its copy.

These references explain concepts, not the live installation's feature matrix.
Confirm runtime, placement, permissions, and exposed tools before promising an
operation. A documented implementation is not proof of rollout or live health.
