"""`oo megabrain`: the Sunport's shared, versioned knowledge for people and agents.

A source keeps exact originals as numbered versions. A packet records what a piece of work found and decided, and
each of its claims names the source versions it rests on. The commands call the /api/v1/megabrain routes as the
signed-in caller and print their JSON, so who may read or change an item is the API's. A search that may find more
soon, a read that stops before a long text's end and a read of a version with no text say so on stderr: the read with
how to read on, the version with why it has none and what to do. The names and limits below mirror
the API's own. A new Sunport starts with Megabrain
on; an older one keeps it off until a Sunport administrator turns it on (oo sunport megabrain on).
"""

from __future__ import annotations

import base64
from contextlib import contextmanager, suppress
import mimetypes
from pathlib import Path
import re
import sys
import time
from urllib.parse import quote
from uuid import UUID

from . import confirm, transport
from .display import dumps
from .errors import CliError

ROUTES = {
    "root": "/api/v1/megabrain",
    "settings": "/api/v1/megabrain/settings",
    "me": "/api/v1/megabrain/me",
    "search": "/api/v1/megabrain/search",
    # What an agent's runtime asks before a turn; oo searches instead.
    "recall": "/api/v1/megabrain/recall",
    "sources": "/api/v1/megabrain/sources",
    "packets": "/api/v1/megabrain/packets",
    "owners": "/api/v1/megabrain/owners",
    "index": "/api/v1/megabrain/index",
    "noteRequests": "/api/v1/megabrain/note-requests",
    "agentFiles": "/api/v1/megabrain/agent-files",
    "uploads": "/api/v1/megabrain/uploads",
}
AUDIENCES = ("owner", "team", "sunport")
SOURCE_KINDS = ("note", "file", "url", "repo_file", "thread", "run_output")
EXPLORE_CATEGORIES = ("skill", "workflow")
PACKET_STATUSES = ("published", "superseded", "withdrawn")
# The Sunport's request-body limit, and the most content one request carries, a note's text or a file's bytes: just
# under 6 MiB, so that its base64 and the largest request around it fit one call (the contract derives it).
REQUEST_BYTES = 8 * 1024 * 1024
CONTENT_BYTES = 6_133_899
# A file larger than that is sent as an upload's parts of this size, each a request of its own, so its size is bound only
# by the Sunport's disk; the Sunport then reads it through, for as long as the longest request waits.
PART_BYTES = 4 * 1024 * 1024
FINISHING_READS = transport.MAX_MAX_TIME_SECONDS
# A keep the Sunport reads a file for itself, a reply file of any size: as long as any request waits.
KEEP_WAIT = {"timeout": transport.MAX_TIMEOUT_SECONDS, "max_time": transport.MAX_MAX_TIME_SECONDS}
# An item as an agent passes it on in a message: megabrain:packet/ID, or megabrain:source/ID, @N for one version.
REF = re.compile(r"^megabrain:(packet|source)/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
                 r"(?:@([1-9][0-9]{0,8}))?$")
# The kind of source each origin makes, unless --kind says otherwise. A run's origin is the Sunport's to record.
ORIGIN_KINDS = {"url": "url", "repo": "repo_file", "thread": "thread"}
# Why the reader couldn't read a version, by the reason the Sunport gives (textReason), and what to do about it.
UNREADABLE = {
    "password": "it needs a password. Keep a copy without one",
    "damaged": "it is damaged, or not built the way its kind of file should be. Keep a copy saved again from the app that "
               "made it",
    "limits": "it is larger or has more parts than the reader takes. Keep it split into smaller files",
    "memory": "the reader ran out of memory reading it. Keep it split into smaller files",
    "time": "reading it took longer than the reader allows. Keep it split into smaller files",
}


def add_parsers(groups, connection) -> None:
    megabrain = groups.add_parser("megabrain", parents=[connection], help="shared sources and packets of earlier work",
                                  description=(
        "Megabrain is the Sunport's shared, versioned knowledge for people and agents. A source keeps exact "
        "originals as numbered versions: a note, a file, a captured web page, a file at a commit, an excerpt of a "
        "thread or a run's output. A packet records what a piece of work found and decided: each claim names the "
        "source versions it rests on, and may quote the exact passage, so someone else can check the work and carry "
        "on from it. A published packet never changes; a correction publishes a new one that supersedes it. Every "
        "read says whether a claim is stale: a source it rests on was withdrawn or deleted, or has a newer version "
        "that doesn't still hold the claim's quote. Reread the current source before relying on a stale claim.\n\n"
        "An item's audience says who may read it: owner (its owner, and the owner's agents while they act for "
        "them; the default), team (people who share a team with the owner now) or sunport (everyone who may read "
        "Megabrain; connected agents that read Megabrain read it too, and their vendors get what they read). "
        "Wherever an ID is asked for, the item's reference works too: megabrain:packet/ID, or "
        "megabrain:source/ID with @N for version N. A new Sunport starts with Megabrain on; on an older one it is off "
        "until a Sunport administrator turns it on (oo sunport megabrain on), and while it's off, every command but "
        "status answers megabrain_off."), epilog=(
        "examples:\n"
        "  oo megabrain status\n"
        "  oo megabrain search \"billing retries\" --kind packet\n"
        "  oo megabrain packet show megabrain:packet/PACKET_ID\n"
        "  oo megabrain source show megabrain:source/SOURCE_ID@2\n"
        "  oo megabrain source add --title \"Retry design\" --file retries.md --audience team\n"
        "  oo megabrain propose \"Deploys freeze on Fridays.\" --audience sunport\n"
        "  oo megabrain packet publish --file packet.json"))
    commands = megabrain.add_subparsers(dest="megabrain_command")
    commands.add_parser("status", parents=[connection],
                        help="whether Megabrain is on, whether its content is encrypted, and what waits to be indexed",
                        description=(
        "Print whether Megabrain is on (enabled), whether its content is encrypted with the Sunport's content key "
        "(protected), when it was last turned on or off (changedAt), where it makes meaning (meaning: local, on the "
        "Sunport, or hosted, by Gemini through its model proxy) and, while it's on, how many items wait to be "
        "read or indexed, why indexing is stuck when it is, and the languages of the passages search may show you, "
        "each with how many, and the last 7 days' searches and agents' turns recall added to (index: pending, error, "
        "languages and week). While the text of large sources waits for its meaning, which is made a slice of "
        "passages at a time, index.meaning says how many of their passages have it so far (passages), of how many "
        "(of), and whether the hosted model makes it (hosted), each passage then sent through the model proxy and "
        "billed like other model use; they are found by their words meanwhile. While a model reads pictures, "
        "index.pictures says how many pages of the documents begun it is through (pages), of how many (of). It also "
        "says whether the Sunport "
        "keeps chat files "
        "(keepChatFiles: a file a person sends in the web chat, and a file an agent shows them there, kept for them "
        "automatically) and, for a person, whether theirs are (keepMyChatFiles), and whether it keeps agents' files "
        "(keepAgentFiles: the documents each agent writes in its workspace, kept as that agent's own), and whether "
        "scanned pages, photos and screenshots go to Anthropic's Claude through the model proxy to have their text read, "
        "each page billed (readPictures), and whether each search's question, each message recall is asked for and the "
        "passages found go to Anthropic's Claude through the model proxy to be ranked, each search and each recall billed "
        "(ranking). While that is on, index.ranking.error says why its last call failed, so that search or recall went "
        "without it (timeout, unreachable, refused or invalid_answer), and is null after one that worked. Any signed-in "
        "caller reads it; the "
        "index takes megabrain.read. An administrator turns it on or off with oo sunport megabrain."))
    chat = commands.add_parser("chat-files", parents=[connection], help="whether your own chat files are kept in Megabrain",
                               description=(
        "Turn on or off keeping your own chat files in Megabrain: a file you send in the web chat, and a file an agent "
        "shows you there, kept for you alone as a source, found by search, instead of expiring after a day. They are "
        "kept while the Sunport keeps chat files (an administrator's choice, oo sunport megabrain chat-files) and "
        "yours is on, as it is until you turn it off. Only a person has a choice; it needs no permission. What was "
        "kept stays: delete it with oo megabrain source delete. Prints the status, as oo megabrain status does."))
    chat.add_argument("state", choices=("on", "off"), help="on keeps your chat files, off stops keeping them")
    propose = commands.add_parser("propose", parents=[connection], help="propose a note for the team, for the person to save",
                                  description=(
        "As an agent in a person's own web chat turn, propose one short note others here will need later: a decision, "
        "a fact about the company, its customers or its systems, or how to do a recurring task. The chat shows the "
        "person a card with it: they edit it, choose who can find it (themselves, their team or everyone on the "
        "Sunport) and save it to Megabrain as their own note, or dismiss it; nothing is saved until they do, and no "
        "key or agent can save it for them. Use it instead of writing shared facts into your own memory files: one "
        "fact per note, in plain words that stand alone, without secrets or people's private details. It takes "
        "megabrain.read, a read-only turn's too: it writes nothing. Anywhere else, such as a chat app, a schedule or a task another agent passed on, no card is "
        "shown and card is none, with why; a note the person already saved answers card saved, with its ref, to cite. "
        "A person keeps a note themselves with oo megabrain source add --text."),
                                  epilog=(
        "examples:\n"
        "  oo megabrain propose \"Invoices go out on the 3rd working day; Dana approves any over 10k EUR.\"\n"
        "  oo megabrain propose \"Staging deploys freeze on Fridays after 14:00 UTC.\" --audience sunport"))
    propose.add_argument("text", help="the note, at most 2000 characters")
    propose.add_argument("--audience", choices=("team", "sunport"),
                         help="whom you suggest it is for: team (the person's team, the default) or sunport (everyone: "
                              "connected agents that read Megabrain read it too, and their vendors get what they read); "
                              "the person chooses")
    search = commands.add_parser("search", parents=[connection], help="find packets and sources by their words and meaning",
                                 description=(
        "Search the packets and sources you may read, best match first, and print the hits as JSON. A hit is an "
        "item with the passage that matched best: its kind, ID, reference and title; the passage's number "
        "(passage), where it is (locator, such as a page, a slide or a heading), an excerpt of it and the passage "
        "whole (text); how many passages the item has (passageCount); the passage's language (language, an ISO "
        "639-1 code, null when too short to tell); how it was found (match: words, meaning or both); its audience, "
        "owner (kind and name), whether it is stale and when it changed. Of items made alike, as from one template, "
        "a search shows three and folds the rest under the first, whose alike says how many (count) and names the "
        "first ten (refs): "
        "when the one you want may be among them, read them or search again with a word that tells it apart. "
        "Search looks two ways at once. By words: passages holding every word of the query, whole, with case and "
        "accents folded, or a word few passages hold, rarer words counting for more; the title's words count with "
        "the first passage. By meaning: a model on the Sunport "
        "finds passages that say the same thing in other words or another language, each passage carrying its "
        "title. While some items' meaning is still being indexed (indexing), oo says so: the same search may find "
        "more soon. Read a hit's text first. When it doesn't answer and the source has many passages, search "
        "within it with --source: the same query over that source's newest version's passages, one hit per "
        "passage. Read a source from its hit's passage on with oo megabrain source show SOURCE_ID --passage N. "
        "A first page's languages are those of the passages it looked through, most first: when a search in your "
        "language doesn't answer and languages lists others, search again in them, with the words a document in "
        "that language would use. When nextCursor is not null, pass it to --cursor for the next page; one search "
        "ranks at most its best 100 matches by words and 100 by meaning, and its cursor ends there."), epilog=(
        "examples:\n"
        "  oo megabrain search \"billing retries\" --kind packet\n"
        "  oo megabrain search \"what to do when a truck breaks down at night\" --source megabrain:source/SOURCE_ID"))
    search.add_argument("query", help="what to look for, in words or a question, at most 500 characters")
    search.add_argument("--kind", choices=("all", "packet", "source"), help="only packets or only sources (default all)")
    search.add_argument("--source", metavar="SOURCE_ID",
                        help="search within one source, by its ID or megabrain:source/ reference: when a hit's text "
                             "doesn't answer and the source has many passages (passageCount); a source you may not "
                             "read is megabrain_not_found")
    _page(search)

    shares = commands.add_parser("shares", parents=[connection], help="see who can read one of your items remotely",
                                 description=(
        "As the owner, check each connected agent's name, issuer and binding ID before sharing. "
        "The shared field says whether that binding already has access. A source needs its current version."))
    grant = commands.add_parser("share", parents=[connection], help="share one item with a remote agent",
                                description=(
        "Sign in as the owner. Share this source version's text and note or this packet's objective and claims. "
        "Citations stay here. A new source version stops sharing. For an artifact, review the HTML and "
        "everything embedded in it before allowing a copy. Copies survive when you stop sharing."))
    revoke = commands.add_parser("unshare", parents=[connection], help="stop one remote agent reading this item",
                                 description="Stop further reads by that binding. Copies already made stay with their recipients.")
    for parser in (shares, grant, revoke):
        parser.add_argument("ref", type=shared_ref, help="megabrain:source/ID@N for version N or megabrain:packet/ID")
    for parser in (grant, revoke):
        parser.add_argument("--binding", required=True, type=lambda value: str(UUID(value)), metavar="BINDING_ID",
                            help="one binding ID from oo megabrain shares")
    grant.add_argument("--include-html", action="store_true",
                       help="for a published artifact, let the other Sunport copy its HTML and any embedded data")
    confirm.risky(grant, _share_question)

    source = commands.add_parser("source", parents=[connection], help="keep, read, version, withdraw and delete sources",
                                 description=(
        "A source keeps exact originals as numbered versions. Adding one keeps version 1, and update keeps the "
        "next; earlier versions stay as they were, and the claims that cite them become stale unless the new "
        "version still holds their quote. Each version's text is read once, on the Sunport. Typed text, and a "
        "UTF-8 file unless its type or name says PDF or HTML, is its own text at once; a PDF, a Word, PowerPoint or "
        "Excel file, an OpenDocument file or an HTML page is read in the background within moments, with where each "
        "page, slide, sheet or heading starts. A text file or a document larger than about 6 MiB is read in the "
        "background too, whatever its size, which takes longer the larger it is: until then it is found by its title and note, and "
        "oo megabrain status says when it waits for room on the Sunport's disk. Withdrawing keeps the source and marks it, with your reason; deleting "
        "removes every version's content and text, and the quotes of it. source show says whether you may add a "
        "version (canAddVersion) and withdraw or delete it (canChange)."), epilog=(
        "examples:\n"
        "  oo megabrain source add --title \"Retry notes\" --text \"Retries stop after the third 503.\"\n"
        "  oo megabrain source add --title \"Q3 report\" --file q3.pdf --audience team\n"
        "  oo megabrain source add --title \"Signed contract\" --attachment ATTACHMENT_ID\n"
        "  oo megabrain source add --title \"Q3 report\" --reply-file THREAD_ID FILE_ID\n"
        "  oo megabrain source show SOURCE_ID --content\n"
        "  oo megabrain source show megabrain:source/SOURCE_ID@2 --passage 14\n"
        "  oo megabrain source update SOURCE_ID --file q3.pdf --note \"Corrected totals\"\n"
        "  oo megabrain source withdraw SOURCE_ID --reason \"Replaced by the audited report\""))
    sources = source.add_subparsers(dest="source_command")
    add = sources.add_parser("add", parents=[connection],
                             help="keep a new source: text, standard input, a file, a chat attachment or an agent's reply file", description=(
        "Keep a new source as its version 1, and print it with its reference. --text keeps the text given and "
        "--stdin what standard input holds, both as a note; --file keeps a file's exact bytes, with its media type "
        "and name, as a file, and so does --attachment with a chat attachment you uploaded with this credential, "
        "which otherwise expires a day after its upload. --reply-file keeps a file an agent showed in a reply of a "
        "conversation you may read (oo chat get lists them). The Sunport records its origin. Where other content came from "
        "makes it that kind of source "
        "instead: --page a captured web page (url), --repo with --path and --commit a file at a commit (repo_file), "
        "and --thread an excerpt of a conversation you may read (thread), with --message one of its messages; the "
        "Sunport refuses a conversation or message it can't find for you. What a run keeps records the run itself, "
        "from the run's own credential. A note holds just under 6 MiB of text; --file and --reply-file take any size "
        "the Sunport has room for, --file sent in parts when it is larger, with how far it got shown on a terminal. "
        "--file takes several files: each is kept as a source "
        "of its own, titled by its "
        "name, with the same audience, note and origin, in order; a file refused is printed with its error on standard "
        "error, the rest are still kept, and oo exits 1. --title takes one file only. --drive-file with one --file "
        "keeps a copy of that Google Drive file in step: keeping it again for the same audience adds a version to "
        "your source kept from it when its bytes changed, and nothing when they didn't; source list --from "
        "drive:FILE_ID finds it. A file kept with --repo and --path is kept in step the same way, by its repository and "
        "path, whatever the commit; source list --from repo:REPOSITORY:PATH finds it (a repository with a colon in it "
        "isn't kept in step)."
        " --supersedes names the older source this one replaces, one you may add a version to: both "
        "stay as kept, and search shows this one in that one's place and marks that one superseded by it."))
    add.add_argument("--title", help="what it is, at most 200 characters; a file kept without it is titled by its name")
    _content(add, several=True)
    add.add_argument("--kind", choices=SOURCE_KINDS, help="what it is, when its content and origin say otherwise")
    add.add_argument("--audience", choices=AUDIENCES,
                     help="who may read it: owner (the default), team or sunport (everyone: connected agents that "
                          "read Megabrain read it too, and their vendors get what they read)")
    add.add_argument("--note", help="why it matters or what to look at; searched with it")
    add.add_argument("--drive-file", metavar="FILE_ID",
                     help="with one --file: the Google Drive file it is a copy of, which keeps your copy in step")
    add.add_argument("--supersedes", metavar="SOURCE",
                     help="the older source this one replaces, by its ID or megabrain:source/ reference")
    # --url already names the Sunport, as --sunport does.
    origin = add.add_mutually_exclusive_group()
    origin.add_argument("--page", metavar="URL", help="the http(s) address of the web page it was captured from")
    origin.add_argument("--repo", metavar="REPOSITORY", help="the repository of a file at a commit, with --path and --commit")
    origin.add_argument("--thread", metavar="THREAD_ID", help="the conversation it is an excerpt of, one you may read")
    add.add_argument("--path", help="with --repo: the file's path in the repository")
    add.add_argument("--commit", help="with --repo: the commit's hash")
    add.add_argument("--message", metavar="MESSAGE_ID", help="with --thread: the message of that conversation it is from")
    listing = sources.add_parser("list", parents=[connection], help="the sources you may read",
                                 description="List sources you may read. With --category, find skills or workflows on "
                                             "Explore. Pass the item's explore.ref to oo megabrain source show to "
                                             "review the listed version. A newer version may exist.")
    listing.add_argument("--mine", action="store_true", help="only the sources you own")
    listing.add_argument("--from", dest="kept_from", metavar="PLACE",
                         help="only those kept from a chat file: upload:ATTACHMENT_ID, or replyFile:THREAD_ID:FILE_ID for a "
                              "file an agent showed; from a Google Drive file kept with --drive-file: drive:FILE_ID; or "
                              "from a file kept with --repo and --path: repo:REPOSITORY:PATH")
    listing.add_argument("--category", choices=EXPLORE_CATEGORIES, help="only sources listed in this category on Explore")
    listing.add_argument("--query", metavar="TEXT", help="with --category, match all these words in the title, ignoring "
                                                        "case and accents (up to 500 characters)")
    _page(listing)
    explore = sources.add_parser("list-on-explore", parents=[connection], help="list a skill or workflow on Explore, or remove it",
                                 description="List a UTF-8 text version of your source as a skill or workflow. Only the owner "
                                             "with megabrain.read and megabrain.write can list or change the version. "
                                             "The audience stays the same. Adding a version keeps the one you listed. "
                                             "With both permissions you can remove your listings or those of agents you own. "
                                             "With megabrain.read and megabrain.manage you can remove any listing you can read.")
    explore.add_argument("source", metavar="SOURCE_ID[@N]", type=_explore_source,
                         help="SOURCE_ID@N or megabrain:source/SOURCE_ID@N to list version N, SOURCE_ID alone to remove the listing")
    explore.add_argument("category", choices=(*EXPLORE_CATEGORIES, "off"), help="off removes only the listing")
    confirm.risky(explore, _explore_question)
    show = sources.add_parser("show", parents=[connection], help="a source and its versions, or one version's text",
                              description=(
        "Print a source with its versions as JSON: each version's number, ID (a claim's sourceVersionId), size, "
        "SHA-256, media type, name, note, who captured it when, the run that kept it (producedBy: its run, the "
        "person it acted for and the agents it passed through; null for a person's own keep), the sign-in the "
        "person acted through (via: a works-as-you sign-in's agent tool, such as Claude Code; null otherwise), where "
        "a version kept from a conversation's file, an agent's own files or a Code session's file came from (origin; "
        "null otherwise), and what "
        "text it holds (text): utf8 (its own UTF-8 text), extracted (text read from a document), none (nothing to "
        "read, as in an image, an archive or a scanned PDF), unreadable (a document the reader gave up on; textReason "
        "says why when it does: password, damaged, limits, memory or time) or null "
        "(not read yet: a document waits a moment for the reader, a file larger than about 6 MiB "
        "as long as reading it takes). The source's origin says where it came from: a "
        "web page, a file at a commit, a conversation and message, a run (with the conversation it was in, threadId, "
        "when you may read it), an agent and the file's path among its own files (vm), or a Code session and path. "
        "It lists the "
        "newest 100 packets citing it that you may read (citedBy) and how many there are (citedByTotal).\n\n"
        "--content prints the newest version's text, and --version N, or a reference ending in @N, that "
        "version's. A long text is read passage by passage: one read returns as many passages as fit in 32,000 "
        "characters (passages: first, last and total), from passage 1 or from --passage N, and oo says how to "
        "read on. A version with no text to read prints null, and oo says why and what to do; --output writes its exact "
        "bytes to a file."))
    _item(show, "source")
    # Not --version's own dest: that is oo --version.
    show.add_argument("--version", dest="number", type=int, metavar="N", help="one version, by its number")
    show.add_argument("--content", action="store_true", help="the newest version's text, unless --version names another")
    reading = show.add_mutually_exclusive_group()
    reading.add_argument("--passage", type=int, metavar="N", help="the version's text from passage N on")
    reading.add_argument("--output", metavar="PATH", help="write the version's exact bytes to this file")
    show.add_argument("--overwrite", action="store_true", help="with --output, replace an existing file")
    update = sources.add_parser("update", parents=[connection], help="keep new content as a source's next version")
    _item(update, "source")
    _content(update)
    update.add_argument("--note", help="what changed, or what to look at")
    update.add_argument("--supersedes", metavar="SOURCE",
                        help="the older source this source now replaces, by its ID or megabrain:source/ reference")
    withdraw = sources.add_parser("withdraw", parents=[connection],
                                  help="withdraw a source: it stays, and claims that cite it become stale")
    _item(withdraw, "source")
    withdraw.add_argument("--reason", required=True, help="why, in a sentence; its readers see it")
    delete = sources.add_parser("delete", parents=[connection], help="delete a source with the content of every version")
    _item(delete, "source")
    confirm.risky(delete, "Delete the source {source} with the content of every version? Packets that cite it show it as "
                          "deleted, without their quotes of it.")

    packet = commands.add_parser("packet", parents=[connection], help="publish, read, withdraw and delete packets",
                                 description=(
        "A packet records what a piece of work found and decided, for whoever continues it: its title, objective "
        "and claims, each a finding, decision, next step or open question resting on exact source versions and "
        "quoting the passages it rests on, and the run that published it. A published packet never changes: "
        "publish a correction with supersedes, and the packet it names becomes superseded. Withdrawing keeps a "
        "packet and marks it, with your reason. packet show gives each basis's quote, if you may read its source, "
        "and whether the source's newest version still holds it (quoteHolds)."),
                                 epilog=(
        "examples:\n"
        "  oo megabrain packet publish --file packet.json\n"
        "  oo megabrain packet list --mine\n"
        "  oo megabrain packet show megabrain:packet/PACKET_ID\n"
        "  oo megabrain packet withdraw PACKET_ID --reason \"The test run was on the wrong branch\""))
    packets = packet.add_subparsers(dest="packet_command")
    publish = packets.add_parser("publish", parents=[connection], help="publish a packet from its JSON",
                                 description=(
        "Publish a packet from a JSON file or standard input, and print it with its reference. It holds title, "
        "objective, audience (owner unless given), claims and, if needed, sources and supersedes. Each claim has "
        "a kind (finding, decision, next_step or open_question), its text and its basis: the source versions it "
        "rests on, each {\"sourceVersionId\": ID} from source show, or {\"source\": KEY} for one of the packet's "
        "own sources, which are kept with it in the same step and take a key besides the fields of a new source. "
        "Either kind of basis may add a locator, such as a page or a line range, and a quote: the exact passage the "
        "claim rests on, at most 1,000 characters, which must be in that version's text (spacing may differ), or "
        "the packet is refused (megabrain_basis_invalid). So is a quote of a version still being read. A document "
        "sent along in sources is read only after the packet is kept, so only text, typed or a UTF-8 file, can be "
        "quoted there: cite a document without a quote, or keep it first with source add and quote its version "
        "once read. A quote keeps the claim current through later versions that still hold it. supersedes names "
        "the packet this one corrects. oo skill megabrain shows a whole packet."))
    body = publish.add_mutually_exclusive_group(required=True)
    body.add_argument("--file", metavar="PATH", help="the packet's JSON file")
    body.add_argument("--stdin", action="store_true", help="read the packet's JSON from standard input")
    show = packets.add_parser("show", parents=[connection],
                              help="a packet: its claims, whether each is stale, and the run that published it")
    _item(show, "packet")
    listing = packets.add_parser("list", parents=[connection], help="the packets you may read")
    listing.add_argument("--mine", action="store_true", help="only the packets you own")
    listing.add_argument("--status", choices=PACKET_STATUSES, help="only published, superseded or withdrawn packets")
    _page(listing)
    withdraw = packets.add_parser("withdraw", parents=[connection], help="withdraw a packet: it stays, marked withdrawn")
    _item(withdraw, "packet")
    withdraw.add_argument("--reason", required=True, help="why, in a sentence; its readers see it")
    delete = packets.add_parser("delete", parents=[connection], help="delete a packet and its claims")
    _item(delete, "packet")
    confirm.risky(delete, "Delete the packet {packet} and its claims?")

    agent_files = commands.add_parser("agent-files", parents=[connection], help="what Megabrain keeps of each agent's own files",
                                      description=(
        "Print, for each agent whose own files the Sunport keeps (while an administrator keeps agents' files: oo "
        "sunport megabrain agent-files on), who may find them (audience), whether its memory goes with them "
        "(shareMemory) and whether you may change these (canSetAudience), "
        "how many of its files Megabrain holds (kept), when it was last tried and "
        "last read through (triedAt, checkedAt), why the last reading failed (error: a code, null after one that went "
        "through), and what that reading left out (leftOut: how many for each reason, among them the files the "
        "workspace's .gitignore files leave out (ignored), and each file left out for its name or what it holds, or "
        "waiting for room on the "
        "Sunport's disk (no_room: a file is kept whatever its size, as the disk has room), for a large file to stop "
        "changing (changing: one over 6,133,899 bytes that changed is kept once two readings in a row find it the "
        "same), for the artifact published from it (artifact) or for a VM that sends it fast enough (slow)). An "
        "agent's owner sees "
        "their agents, an administrator every one, nobody else any. audience sets who may find an agent's kept files: "
        "its owner alone (owner, as kept), its owner's team (team) or everyone who may read Megabrain (sunport); the "
        "files kept and those to come. Its memory (MEMORY.md, memory.md, memory/, DREAMS.md, dreams.md, skills/, a "
        "Hermes agent's .hermes/memories/MEMORY.md) stays the owner's unless memory on shares it with them too "
        "(shareMemory, off by default). Each person's profile (users/, a Hermes agent's .hermes/memories/USER.md) "
        "always stays the owner's, and so does a file any version of which is over 6,133,899 bytes and not read by "
        "Megabrain as text (a PDF, Office or HTML file that large; a text that large until it is read). Only the "
        "agent's owner sets either, signed in themselves, once Megabrain has read the agent. owner again narrows "
        "every one at once, and memory off its memory; a new owner starts with owner and memory off."), epilog=(
        "examples:\n"
        "  oo megabrain agent-files\n"
        "  oo megabrain agent-files audience AGENT_ID team\n"
        "  oo megabrain agent-files memory AGENT_ID on"))
    agent_file_commands = agent_files.add_subparsers(dest="agent_files_command")
    # Without a command, oo megabrain agent-files prints each agent's files instead of this help.
    agent_files.set_defaults(command_dest="group")
    widen = agent_file_commands.add_parser("audience", parents=[connection], help="who may find an agent's kept files")
    widen.add_argument("agent", metavar="AGENT_ID", help="the agent's ID, as oo megabrain agent-files lists it")
    widen.add_argument("audience", choices=AUDIENCES, help="owner (yours alone), team (your team) or sunport (everyone)")
    share = agent_file_commands.add_parser("memory", parents=[connection],
                                           help="whether an agent's memory goes to whom its audience names too")
    share.add_argument("agent", metavar="AGENT_ID", help="the agent's ID, as oo megabrain agent-files lists it")
    share.add_argument("share", choices=("on", "off"), help="on: its memory goes with its files; off: it stays yours (the default)")
    owners = commands.add_parser("owners", parents=[connection], help="what each owner keeps, and deleting it all",
                                 description=(
        "Print how many packets and sources each owner has and how many bytes they hold, without reading them. "
        "delete deletes everything one person or agent owns, such as when they leave; packets that cite their "
        "sources show those as deleted. Both are an administrator's (megabrain.manage)."), epilog=(
        "examples:\n"
        "  oo megabrain owners\n"
        "  oo megabrain owners delete person PERSON_ID"))
    owner_commands = owners.add_subparsers(dest="owners_command")
    # Without a command, oo megabrain owners prints the counts instead of this help.
    owners.set_defaults(command_dest="group")
    remove = owner_commands.add_parser("delete", parents=[connection], help="delete everything one owner has")
    remove.add_argument("kind", choices=("person", "agent"), help="whether the owner is a person or an agent")
    remove.add_argument("owner", metavar="OWNER_ID", help="the owner's ID, as oo megabrain owners lists it")
    confirm.risky(remove, "Delete every packet and source the {kind} {owner} owns?")
    everything = commands.add_parser("delete-all", parents=[connection],
                                     help="delete every packet and source on this Sunport", description=(
        "Delete every packet and source on this Sunport, for everyone, with every version's content. Megabrain "
        "stays on or off as it is. It is an administrator's."))
    everything.add_argument("--confirm", required=True, choices=("delete-all",),
                            help="delete-all, to confirm; an agent passes it only once the person confirmed it in chat")


def _content(parser, several: bool = False) -> None:
    content = parser.add_mutually_exclusive_group(required=True)
    content.add_argument("--text", help="the text itself")
    content.add_argument("--stdin", action="store_true", help="the text standard input holds")
    if several:
        content.add_argument("--file", metavar="PATH", nargs="+", action="extend",
                             help="a file, or several, each kept as its exact bytes, of any size the Sunport has room for")
    else:
        content.add_argument("--file", metavar="PATH",
                             help="a file, kept as its exact bytes, of any size the Sunport has room for")
    content.add_argument("--attachment", metavar="ATTACHMENT_ID", type=lambda value: str(UUID(value)),
                         help="a chat attachment you uploaded in the last day, kept as its exact bytes")
    content.add_argument("--reply-file", nargs=2, metavar=("THREAD_ID", "FILE_ID"),
                         help="a file an agent showed in a reply of a conversation you may read; the Sunport records "
                              "the conversation, and the message when one names the file")
    content.add_argument("--chat-message", nargs=2, metavar=("THREAD_ID", "MESSAGE_ID"),
                         help="a message of a conversation you may read, kept as it was said (kind thread unless "
                              "--kind says otherwise); the Sunport records the conversation and the message")


def _item(parser, kind: str) -> None:
    parser.add_argument(kind, metavar=f"{kind.upper()}_ID", help=f"the {kind}'s ID, or its megabrain:{kind}/ reference")


def _page(parser) -> None:
    parser.add_argument("--limit", type=int, metavar="N", help="how many, 1 to 100 (default 20)")
    parser.add_argument("--cursor", help="where the next page starts: nextCursor from the last one")


def run(args, credential) -> int:
    command = args.megabrain_command
    if command == "status":
        print(dumps(setting(credential, None)))
        return 0
    if command == "search":
        source = _within(args.source) if args.source is not None else None
        query = _query(q=args.query, kind=args.kind, source=source, limit=args.limit, cursor=args.cursor)
        hits = _answer(credential, "GET", ROUTES["search"], query=query)
        print(dumps(_lean(hits), separators=(",", ":")))
        if hits.get("indexing") is True:
            print("Megabrain is still making some items' meaning or reading pictures, or can't reach its hosted model now: the same search may find more soon.", file=sys.stderr)
        return 0
    if command == "chat-files":
        return _request(credential, "PUT", ROUTES["me"], {"keepChatFiles": args.state == "on"})
    if command in ("shares", "share", "unshare"):
        path = ROUTES["root"] + "/shares"
        if command == "shares":
            return _request(credential, "GET", path, query=_query(ref=args.ref))
        body = {"ref": args.ref, "bindingId": args.binding, "shared": command == "share"}
        if command == "share" and args.include_html:
            body["includeHtml"] = True
        return _request(credential, "PUT", path, body)
    if command == "propose":
        return _request(credential, "POST", ROUTES["noteRequests"], {"text": args.text, **_given(audience=args.audience)})
    if command == "source":
        return _source(args, credential)
    if command == "packet":
        return _packet(args, credential)
    if command == "agent-files":
        if args.agent_files_command == "audience":
            return _request(credential, "PUT", f"{ROUTES['agentFiles']}/{quote(args.agent, safe='')}", {"audience": args.audience})
        if args.agent_files_command == "memory":
            return _request(credential, "PUT", f"{ROUTES['agentFiles']}/{quote(args.agent, safe='')}", {"shareMemory": args.share == "on"})
        return _request(credential, "GET", ROUTES["agentFiles"])
    if command == "owners":
        if args.owners_command == "delete":
            return _request(credential, "DELETE", f"{ROUTES['owners']}/{args.kind}/{quote(args.owner, safe='')}")
        return _request(credential, "GET", ROUTES["owners"])
    return _request(credential, "DELETE", ROUTES["root"], {"confirm": args.confirm})


def _lean(page: dict) -> dict:
    """A search's page as an agent reads it in a shell, every hit's field kept: its owner by kind and name, the id
    being the dashboard's, which reads the API itself. Printed without spaces between JSON tokens, a page costs an
    agent about a seventh fewer tokens."""
    def hit(item: dict) -> dict:
        owner = item.get("owner")
        if isinstance(owner, dict) and "id" in owner:
            return {**item, "owner": {key: value for key, value in owner.items() if key != "id"}}
        return item
    return {**page, "items": [hit(item) for item in page.get("items", [])]}


def setting(credential, state: str | None, value: str | None = None) -> dict:
    """Whether Megabrain is on, where it makes meaning, whether it keeps chat files and agents' files and whether a model
    reads pictures or ranks what search finds, after changing one of these when STATE says so, and while it's on what
    waits to be indexed (oo megabrain status reads it, oo sunport megabrain
    on|off|meaning|chat-files|agent-files|pictures|ranking changes it, as Settings › Megabrain shows them; offer off answers
    the offer to administrators while it's off not now, as its banner's Not now does)."""
    if state is None:
        status = _answer(credential, "GET", ROUTES["root"])
    elif state == "meaning":
        status = _answer(credential, "PUT", ROUTES["settings"], {"meaning": value})
    elif state == "chat-files":
        status = _answer(credential, "PUT", ROUTES["settings"], {"keepChatFiles": value == "on"})
    elif state == "agent-files":
        status = _answer(credential, "PUT", ROUTES["settings"], {"keepAgentFiles": value == "on"})
    elif state == "pictures":
        status = _answer(credential, "PUT", ROUTES["settings"], {"readPictures": value == "on"})
    elif state == "ranking":
        status = _answer(credential, "PUT", ROUTES["settings"], {"ranking": value == "on"})
    elif state == "offer":
        status = _answer(credential, "PUT", ROUTES["settings"], {"offer": False})
    else:
        status = _answer(credential, "PUT", ROUTES["settings"], {"enabled": state == "on"})
    # Every dashboard page reads the status, so counting what waits has a route of its own. That route needs
    # megabrain.read, which the status doesn't, and Megabrain may be off by then: either way there is no index to show.
    if status.get("enabled") is True:
        try:
            status["index"] = _answer(credential, "GET", ROUTES["index"])
        except transport.RequestFailure as exc:
            if exc.code != "api_forbidden":
                raise
        except CliError as exc:
            if exc.result["error"]["code"] != "megabrain_off":
                raise
    return status


def _source(args, credential) -> int:
    command = args.source_command
    if command == "add":
        files = args.file or [None]
        if args.drive_file and (len(files) != 1 or files[0] is None):
            raise CliError("invalid_arguments", "--drive-file goes with one --file, the copy of that Drive file.")
        if args.repo and len(files) > 1:
            raise CliError("invalid_arguments", "--repo with --path names one file: keep each file with its own --path.")
        if args.supersedes and len(files) != 1:
            raise CliError("invalid_arguments", "--supersedes goes with one new source, the one replacing it.")
        if len(files) == 1:
            return _keep(credential, ROUTES["sources"], _new_source(args, files[0]))
        if args.title:
            raise CliError("invalid_arguments", "Each of several files is titled by its name: leave --title out.")
        return _keep_each(args, credential, files)
    if command == "list":
        if args.query is not None and not args.category:
            raise CliError("invalid_arguments", "--query needs --category skill or --category workflow.")
        query = _query(mine="true" if args.mine else None, limit=args.limit, cursor=args.cursor,
                       category=args.category, q=args.query, **{"from": args.kept_from})
        return _request(credential, "GET", ROUTES["sources"], query=query)
    source, version = args.source if command == "list-on-explore" else _target(args.source, "source")
    if command == "show":
        return _show(args, credential, source, version)
    path = f"{ROUTES['sources']}/{source}"
    if command == "list-on-explore":
        if args.category == "off":
            body = {"category": None}
        else:
            if version is None:
                raise CliError("invalid_arguments", "Choose the version to list with SOURCE_ID@N.")
            body = {"category": args.category, "version": version}
        return _request(credential, "PUT", path + "/explore", body)
    if command == "update":
        return _keep(credential, path + "/versions",
                     {"content": _content_of(args, args.file), **_given(note=args.note, supersedes=_supersedes(args))})
    if command == "withdraw":
        return _request(credential, "POST", path + "/withdraw", {"reason": args.reason})
    return _request(credential, "DELETE", path)


def _show(args, credential, source: str, version: int | None) -> int:
    """A source; with --content, --passage, --version or a versioned reference, one version's text; --output, its bytes."""
    if args.number is not None and version not in (None, args.number):
        raise CliError("invalid_arguments", f"The reference names version {version}, and --version {args.number}.")
    version = version or args.number
    path = f"{ROUTES['sources']}/{source}"
    if version is None and not (args.content or args.output or args.passage is not None):
        return _request(credential, "GET", path)
    if version is None:
        version = _answer(credential, "GET", path).get("latestVersion")
        if not isinstance(version, int):
            raise CliError("invalid_response", "The Sunport returned an invalid source.")
    path = f"{path}/versions/{version}"
    if args.output:
        # Written as it arrives, whatever its size, for as long as the longest request waits.
        _request(credential, "GET", path + "/content", output=args.output, overwrite=args.overwrite, response_bytes=None,
                 stream=True, max_time=transport.MAX_MAX_TIME_SECONDS)
        print(dumps({"sourceId": source, "version": version, "saved": args.output}))
        return 0
    read = _answer(credential, "GET", path, query=_query(passage=args.passage))
    print(dumps(read))
    shown = read["version"] if isinstance(read.get("version"), dict) else {}
    if read.get("text") is None and shown.get("text") == "unreadable":
        why = UNREADABLE.get(shown.get("textReason"), "it may be damaged or past the reader's limits")
        print(f"Version {version} couldn't be read: {why}. --output saves its bytes.", file=sys.stderr)
    elif read.get("text") is None and shown.get("text") == "none":
        print(f"Version {version} has no text to read, such as an image, an archive or a scanned page. A model reads scans "
              "and photos once a Sunport administrator turns that on (oo sunport megabrain pictures on). --output saves its "
              "bytes.", file=sys.stderr)
    # One read holds as many passages as fit in an agent message's text; the reference pins this version to read on.
    passages = read["passages"] if isinstance(read.get("passages"), dict) else {}
    last, total = passages.get("last"), passages.get("total")
    if isinstance(last, int) and isinstance(total, int) and last < total:
        print(f"Passages {passages.get('first')}–{last} of {total}: read on with oo megabrain source show "
              f"megabrain:source/{source}@{version} --passage {last + 1}", file=sys.stderr)
    return 0


def _packet(args, credential) -> int:
    command = args.packet_command
    if command == "publish":
        # Sent as written: the API checks it against the publish shape. Its sources may name reply files, which the
        # Sunport reads itself: it waits as long as a keep of one.
        return _request(credential, "POST", ROUTES["packets"], json_source="@-" if args.stdin else "@" + args.file, **KEEP_WAIT)
    if command == "list":
        query = _query(mine="true" if args.mine else None, status=args.status, limit=args.limit, cursor=args.cursor)
        return _request(credential, "GET", ROUTES["packets"], query=query)
    packet, _ = _target(args.packet, "packet")
    path = f"{ROUTES['packets']}/{packet}"
    if command == "show":
        return _request(credential, "GET", path)
    if command == "withdraw":
        return _request(credential, "POST", path + "/withdraw", {"reason": args.reason})
    return _request(credential, "DELETE", path)


def shared_ref(value: str) -> str:
    """The same reference on each side of a connection, pinned to exactly what was shared."""
    match = REF.fullmatch(value.strip())
    if not match or (match[1] == "source") != bool(match[3]):
        raise CliError("invalid_arguments", "Give megabrain:source/ID@N with its version, or megabrain:packet/ID.")
    return match[0]


def _explore_source(value: str) -> tuple[str, int | None]:
    target = value.strip()
    if "@" in target and ":" not in target:
        target = f"megabrain:source/{target.lower()}"
    return _target(target, "source")


def _explore_question(args) -> str | None:
    if args.category != "off":
        return None
    # A workflow preview can still have a placeholder instead of the parsed ID and version.
    source, version = args.source if isinstance(args.source, tuple) else (args.source, None)
    if version is not None:
        raise CliError("invalid_arguments", "To remove a listing, give the source ID without @N.")
    return f"Remove source {source} from Explore? Only the source owner can list it again."


def _share_question(args) -> str:
    contents = "text and version note" if args.ref.startswith("megabrain:source/") else "objective and claims"
    if args.include_html:
        contents += ", including HTML and embedded data"
    return f"Share {args.ref} ({contents}) with remote binding {args.binding}? The recipient may keep a copy."


def _target(value: str, kind: str) -> tuple[str, int | None]:
    """An item's ID, from its ID or its megabrain: reference, with the version a source's reference names."""
    text = value.strip()
    match = REF.match(text)
    if match and match[1] != kind:
        raise CliError("invalid_arguments", f"That is a {match[1]}'s reference: oo megabrain {match[1]} show reads it.")
    if match and not (kind == "packet" and match[3]):
        return match[2], int(match[3]) if match[3] else None
    try:
        return str(UUID(text)), None
    except ValueError:
        raise CliError("invalid_arguments", f"Give the {kind}'s ID or its megabrain:{kind}/ reference; oo megabrain "
                                            "search finds them.") from None


def _within(value: str) -> str:
    """The source a search looks within. It ranks the newest version's passages, so a reference naming a version would
    number passages of another text."""
    source, version = _target(value, "source")
    if version is not None:
        raise CliError("invalid_arguments", "A search within a source looks in its newest version: leave @N out.")
    return source


def _keep_each(args, credential, files: list[str]) -> int:
    """Keeps each file as a source of its own, in order, each printed on a line of its own; one refused is printed with
    its error on standard error, and the rest are still kept. Exits 1 when any was refused."""
    refused = 0
    for path in files:
        try:
            print(dumps(_keep(credential, ROUTES["sources"], _new_source(args, path), printed=False)))
        except CliError as exc:
            refused += 1
            print(dumps({"file": path, **exc.result}), file=sys.stderr)
        except transport.RequestFailure as exc:
            refused += 1
            print(dumps({"file": path, "error": {"code": exc.code, **exc.details}}), file=sys.stderr)
        except OSError:
            refused += 1
            print(dumps({"file": path, "error": {"code": "io_error", "message": "Cannot read that file."}}),
                  file=sys.stderr)
    return 1 if refused else 0


def _new_source(args, path: str | None = None) -> dict:
    origin = _origin(args)
    message = getattr(args, "chat_message", None)
    held = path or args.attachment or args.reply_file
    if origin and (args.reply_file or message):
        raise CliError("invalid_arguments", "The Sunport records where a reply file or a message comes from itself: "
                                            "leave --page, --repo and --thread out.")
    title = args.title or (Path(path).name[:200] if path else None)
    if not title:
        raise CliError("invalid_arguments", "Give it a --title; only a file is titled by its name without one.")
    kind = args.kind or (ORIGIN_KINDS[origin["kind"]] if origin else "thread" if message else "file" if held else "note")
    return {"title": title, "kind": kind, "content": _content_of(args, path),
            **_given(audience=args.audience, origin=origin, note=args.note, driveFile=args.drive_file,
                     supersedes=_supersedes(args))}


def _supersedes(args) -> str | None:
    """The ID of the older source --supersedes names, from its ID or its megabrain:source/ reference."""
    return _target(args.supersedes, "source")[0] if args.supersedes else None


def _origin(args) -> dict | None:
    """Where a new source came from, when its options say."""
    if any((args.repo, args.path, args.commit)) and not all((args.repo, args.path, args.commit)):
        raise CliError("invalid_arguments", "A file at a commit takes --repo, --path and --commit together.")
    if args.message and not args.thread:
        raise CliError("invalid_arguments", "--message goes with --thread.")
    if args.page:
        return {"kind": "url", "url": args.page}
    if args.repo:
        return {"kind": "repo", "repository": args.repo, "path": args.path, "commit": args.commit}
    if args.thread:
        return {"kind": "thread", "threadId": args.thread, **_given(messageId=args.message)}
    return None


def _content_of(args, file: str | None) -> dict:
    """Content to store, or a reference to a file the Sunport already holds."""
    if args.attachment:
        return {"attachmentId": args.attachment}
    if args.reply_file:
        return {"replyFile": {"threadId": _uuid(args.reply_file[0], "conversation"), "fileId": args.reply_file[1]}}
    if getattr(args, "chat_message", None):
        return {"message": {"threadId": _uuid(args.chat_message[0], "conversation"),
                            "messageId": _uuid(args.chat_message[1], "message")}}
    if file:
        path = Path(file)
        if path.is_dir():
            raise CliError("invalid_arguments", f"{file} is a folder: name its files (for example {file}/*).")
        if path.stat().st_size > CONTENT_BYTES:
            # Sent as an upload before the keep (_keep).
            return {"upload": path}
        with path.open("rb") as handle:
            data = _fits(handle.read(CONTENT_BYTES + 1))
        return {"base64": base64.b64encode(data).decode("ascii"), "mediaType": _media_type(path), "name": path.name}
    if not args.stdin:
        return {"text": _fits(args.text.encode("utf-8")).decode("utf-8")}
    raw = getattr(sys.stdin, "buffer", sys.stdin).read(CONTENT_BYTES + 1)
    try:
        return {"text": _fits(raw.encode("utf-8") if isinstance(raw, str) else raw).decode("utf-8")}
    except UnicodeDecodeError:
        raise CliError("invalid_arguments", "Standard input is not UTF-8 text; keep other bytes with --file.") from None


def _media_type(path: Path) -> str:
    # A compressed file's bytes are the compression's, whatever they hold (report.tar.gz).
    media, compression = mimetypes.guess_type(path.name)
    return media if media and not compression else "application/octet-stream"


def _keep(credential, route: str, body: dict, *, printed: bool = True):
    """Sends a keep, its answer printed as the Sunport sent it, or returned. A file larger than one request carries goes
    first as an upload (_upload), which is dropped when the keep doesn't take it: until it expires, it would hold the
    Sunport's disk."""
    file = body["content"].get("upload")
    upload = _upload(credential, file) if isinstance(file, Path) else None
    # The Sunport reads a reply file itself, which takes as long as the file is large: the keep waits as long as any
    # request may.
    wait = KEEP_WAIT if "replyFile" in body["content"] else {}
    try:
        if upload:
            _send_parts(credential, upload, file)
            body = {**body, "content": {"upload": upload}}
        return _request(credential, "POST", route, body, **wait) if printed else _answer(credential, "POST", route, body, **wait)
    except BaseException:
        if upload:
            with suppress(transport.RequestFailure):
                transport.run_buffered(transport.Request(method="DELETE", path=f"{ROUTES['uploads']}/{upload}",
                                                         base_url=credential.origin, token=credential.token))
        raise


def _upload(credential, file: Path) -> str:
    """Starts an upload of the file; the Sunport refuses one it hasn't room for."""
    upload = _answer(credential, "POST", ROUTES["uploads"], {"name": file.name, "mediaType": _media_type(file),
                                                             "bytes": file.stat().st_size})
    if not isinstance(upload.get("id"), str):
        raise CliError("invalid_response", "The Sunport returned an invalid upload.")
    return upload["id"]


def _send_parts(credential, upload: str, file: Path) -> None:
    """Sends the file's parts in turn, each again when the restarting Sunport didn't answer it, saying how far it got on
    a terminal; then waits while the Sunport reads it through, until its read shows its SHA-256."""
    path = f"{ROUTES['uploads']}/{upload}"
    size = file.stat().st_size
    parts = -(-size // PART_BYTES)
    shown = sys.stderr.isatty()
    with file.open("rb") as handle:
        for number in range(parts):
            with _explained():
                transport.run_buffered(transport.Request(
                    method="PUT", path=f"{path}/parts/{number}", base_url=credential.origin, token=credential.token,
                    raw_value=handle.read(PART_BYTES), max_body_bytes=REQUEST_BYTES, idempotent=True))
            if shown:
                print(f"\rSending {file.name}: {(number + 1) * 100 // parts}%", end="", file=sys.stderr, flush=True)
    if shown:
        print(file=sys.stderr)
    for _ in range(FINISHING_READS):
        if _answer(credential, "GET", path).get("sha256"):
            return
        time.sleep(1)
    raise CliError("megabrain_unavailable", "The Sunport didn't finish reading the file through within an hour: send it again "
                                            "later.")


def _fits(data: bytes) -> bytes:
    _fits_known(len(data))
    return data


def _fits_known(size) -> None:
    if isinstance(size, int) and size > CONTENT_BYTES:
        raise CliError("megabrain_too_large", TOO_LARGE)


def _uuid(value: str, what: str) -> str:
    try:
        return str(UUID(value))
    except ValueError:
        raise CliError("invalid_arguments", f"Give the {what}'s ID.") from None


def _given(**values) -> dict:
    return {name: value for name, value in values.items() if value is not None}


def _query(**values) -> tuple[str, ...]:
    return tuple(f"{name}={value}" for name, value in _given(**values).items())


TOO_LARGE = ("A note holds just under 6 MiB. Keep larger text with source add --file, or keep it as smaller sources "
             "and give each the original URL with --page. One request carries at most 8 MiB. For a larger packet, "
             "split it into smaller requests.")


@contextmanager
def _explained():
    """Megabrain turned off, or not on this Sunport yet, as what to do about it, a request too large to send, before
    it is sent, and a failure that may pass by its name; any other refusal as the API gave it."""
    try:
        yield
    except transport.RequestFailure as exc:
        if exc.code == "api_body_too_large":
            raise CliError("megabrain_too_large", TOO_LARGE) from None
        body = exc.details.get("body")
        error = body.get("error") if isinstance(body, dict) else None
        # A failure that may pass, such as a file its place can't read right now: the Sunport's sentence says to try
        # again, and it is no mistake of the caller's.
        if error == "megabrain_unavailable":
            raise transport.RequestFailure("megabrain_unavailable", details=exc.details) from None
        if error == "megabrain_off":
            raise CliError("megabrain_off", "Megabrain is off on this Sunport. A Sunport administrator turns it on in "
                                            "Settings › Megabrain, or with oo sunport megabrain on.") from None
        # The routes' own 404 says megabrain_not_found; any other means the Sunport doesn't have them yet.
        if exc.code == "api_not_found" and error != "megabrain_not_found":
            raise CliError("megabrain_unavailable", "This Sunport has Megabrain only after its next update.") from None
        raise


def _request(credential, method: str, path: str, body: dict | None = None, *, query: tuple[str, ...] = (),
             json_source: str | None = None, output: str | None = None, overwrite: bool = False,
             response_bytes: int | None = transport.DEFAULT_MAX_RESPONSE_BYTES, stream: bool = False,
             max_time: int = transport.DEFAULT_MAX_TIME_SECONDS, timeout: int = transport.DEFAULT_TIMEOUT_SECONDS) -> int:
    """One call, its answer printed as the Sunport sent it, or written to OUTPUT."""
    with _explained():
        return transport.run_request(transport.Request(
            method=method, path=path, base_url=credential.origin, token=credential.token, queries=query,
            json_value=body, json_source=json_source, output_path=output, overwrite=overwrite,
            max_response_bytes=response_bytes, max_body_bytes=REQUEST_BYTES, stream=stream, max_time_seconds=max_time,
            timeout_seconds=timeout))


def _answer(credential, method: str, path: str, body: dict | None = None, *, query: tuple[str, ...] = (),
            max_time: int = transport.DEFAULT_MAX_TIME_SECONDS, timeout: int = transport.DEFAULT_TIMEOUT_SECONDS) -> dict:
    """One call's JSON answer, for oo to read."""
    with _explained():
        raw = transport.run_buffered(transport.Request(method=method, path=path, base_url=credential.origin,
                                                       token=credential.token, queries=query, json_value=body,
                                                       max_time_seconds=max_time, timeout_seconds=timeout))
    try:
        value = transport.decode_json(raw)
    except (ValueError, UnicodeError):
        value = None
    if not isinstance(value, dict):
        raise CliError("invalid_response", "The Sunport returned an invalid answer.")
    return value
