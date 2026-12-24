"""Plain-text output of `a2a-coord` (S1-ADMIN). Every string that came from the server passes
through `clean` first, so a control character or escape sequence in a field (a peer's label, a task
body) never reaches the terminal. The server already strips them from bodies (the untrusted frame);
this is the second layer."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any, TextIO

from coordination.approval.scopes import scope_text
from coordination.mcp.sanitize import strip_controls
from coordination.text_sanitize import sanitize_preview

#: Upper bound for single-line CLI cell sanitization so URLs and diagnostic messages are not truncated.
_CLI_CLEAN_MAX_LEN = 4096

# Shown by `review show` and `review approve` when the question was written by a session that only named
# its handle, not one that proved it by a binding (#170 point 1).
UNBOUND_QUESTION_NOTICE = (
    "  WARNING: text in this task was written by a session that only named this handle; it did not prove it "
    "holds it (see the messages marked [UNBOUND WRITER]). Check that it is really from your session before you approve."
)


def approve_scope_lines(scope: str) -> list[str]:
    """What the scope lets the session do, in the words of `approval/scopes.py`: the same constant the session
    reads as `allows` in the `approval` block of the task (#170 point 2). Printed before the phrase is asked for."""
    return [f"  scope {clean(scope)} allows: {scope_text(scope)}"]


def clean(value: object) -> str:
    """`value` as single-line text with escape sequences, controls, and bidi overrides removed."""
    return sanitize_preview(str(value), max_len=_CLI_CLEAN_MAX_LEN)


def clean_block(value: object) -> str:
    return strip_controls(str(value))


def _body(out: TextIO, text: str) -> None:
    """Print peer-derived text with `| ` in front of EVERY line. A line that starts any other way was written by the
    CLI, so a peer cannot make its text look like the footer (`--- end of untrusted data ---`, `page 3 of 3`,
    `Every page was viewed.`): whatever it writes, the line starts with `| `. (`splitlines` is used so that
    even a separator the cleaning leaves, such as U+2028, starts a bar line of its own.)"""
    for line in text.splitlines() or [""]:  # splitlines also breaks at U+2028, U+2029, which `clean` leaves
        print(f"| {line}", file=out)


def ts(value: str | None) -> str:
    """`2026-11-16T09:30:00+00:00` as `2026-11-16 09:30Z`; `-` for none."""
    if not value:
        return "-"
    text = clean(value)
    return f"{text[:10]} {text[11:16]}Z" if len(text) >= 16 else text


def table(out: TextIO, headers: Sequence[str], rows: Iterable[Sequence[object]]) -> None:
    body = [[clean(c) if c is not None else "-" for c in row] for row in rows]
    widths = [max(len(h), *(len(r[i]) for r in body)) if body else len(h) for i, h in enumerate(headers)]
    print("  ".join(h.ljust(w) for h, w in zip(headers, widths, strict=True)).rstrip(), file=out)
    for row in body:
        print("  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)).rstrip(), file=out)


def key_list(out: TextIO, result: dict[str, Any]) -> None:
    keys = result.get("keys", [])
    if not keys:
        print("no keys", file=out)
        return
    table(
        out,
        ["KEY ID", "STATUS", "SCOPE", "OWNER", "NODE", "CREATED", "EXPIRES", "LAST USED"],
        [
            [
                k["key_id"], k["status"], k["scope"], k["owner"], k.get("tailnet_node"),
                ts(k["created_at"]), ts(k["expires_at"]), ts(k.get("last_used_at")),
            ]
            for k in keys
        ],
    )  # fmt: skip


def key_issued(out: TextIO, result: dict[str, Any], *, verb: str) -> None:
    """The one place a secret is printed: to the terminal `require_real_terminal` checked."""
    print(f"key {verb}", file=out)
    print(f"  key id:   {clean(result['key_id'])}", file=out)
    print(f"  scope:    {clean(result['scope'])}", file=out)
    print(f"  owner:    {clean(result['owner'])}", file=out)
    if result.get("cards_allowed"):
        print(f"  cards:    {', '.join(clean(c) for c in result['cards_allowed'])}", file=out)
    if result.get("tailnet_node"):
        print(f"  node:     {clean(result['tailnet_node'])}", file=out)
    print(f"  expires:  {ts(result['expires_at'])}", file=out)
    if result.get("replaces"):
        print(f"  replaces: {clean(result['replaces'])}, which works until {ts(result['old_expires_at'])}", file=out)
    print("", file=out)
    print("  This is the only time the secret is shown. It is not stored and cannot be shown again.", file=out)
    print("  Put it in a mode-0600 file now; do not paste it into a chat or a shell history.", file=out)
    print("", file=out)
    print(f"  {clean(result['token'])}", file=out)


def review_list(out: TextIO, result: dict[str, Any]) -> None:
    held = result.get("held", [])
    if not held:
        print("no held tasks", file=out)
        return
    table(
        out,
        ["TASK ID", "PEER", "CARD", "HELD SINCE", "SIZE", "NOTE"],
        [
            [
                h["task_id"], h["peer"], h.get("card"),
                # The time of the CURRENT hold; an older server sends only the first message's time.
                ts(h.get("held_at") or h.get("received_at")), f"{h['size_bytes']} B", _hold_note(h),
            ]
            for h in held
        ],
    )  # fmt: skip


def _hold_note(h: dict[str, Any]) -> str | None:
    if h.get("reviewed_damaged"):
        return "RELEASE RECORD DAMAGED: full history is new"
    released = int(h.get("already_released") or 0)
    if released:
        return f"RE-HELD: {int(h.get('new_messages') or 0)} new"
    return None


def rehold_notice(held: dict[str, Any]) -> list[str]:
    """What a human must know before releasing again: this is not a first hold, and how much is new."""
    if held.get("reviewed_damaged"):
        return ["RE-HELD with a damaged release record: the whole history counts as new."]
    if int(held.get("already_released") or 0) > 0:
        n = int(held.get("new_messages") or 0)
        return [f"RE-HELD: {n} new message(s) since the last release (size above counts only those)"]
    return []


def cap_notice(frame: dict[str, Any]) -> list[str]:
    """What the display cap hid from a human about to decide (#144): parts shortened or summarised, parts and
    tasks beyond the page bound. Empty when the frame is complete. A body that merely spans several pages is
    not cut and gets no notice: the page header says which page it is."""
    if not frame.get("truncated"):
        return []
    cut = sum(
        1
        for task in frame.get("tasks", [])
        for block in (*task.get("messages", []), *task.get("artifacts", []))
        for part in block.get("parts", [])
        if part.get("truncated")
    )
    beyond = int(frame.get("omitted_parts") or 0)
    dropped = int(frame.get("omitted_tasks") or 0)
    clauses = []
    if cut:
        clauses.append(f"{cut} part(s) cut or not shown")
    if beyond:
        clauses.append(f"{beyond} part(s) beyond the page limit not shown")
    if dropped:
        clauses.append(f"{dropped} task(s) not shown at all")
    hidden = ", ".join(clauses) if clauses else "content cut or not shown"
    return [f"CUT AT THE DISPLAY CAP: {hidden}. You have not seen everything the peer sent."]


def _count(value: object) -> int:
    try:
        return max(0, int(value))  # type: ignore[call-overload]
    except (TypeError, ValueError, OverflowError):
        return 0


def _viewed(result: dict[str, Any], total: int) -> list[int]:
    """The pages of the decision scope the server says were viewed, as sorted ints within 1..total. Anything else
    in the reply is ignored, so a malformed answer can only make the human look again."""
    out = set()
    for raw in result.get("pages_viewed") or []:
        if isinstance(raw, int) and not isinstance(raw, bool) and 1 <= raw <= total:
            out.add(raw)
    return sorted(out)


def release_blocker(held: dict[str, Any], task_id: str) -> str | None:
    """Why `review release` must not ask for the phrase (#144), or None. `held` is the `review.show` status of the
    decision scope. Two reasons, both said before any prompt:

    - part of the body cannot be shown whole (a JSON value no page can hold, text cut at a cap, content past the
      page bound): the human cannot have seen it, so it can only be denied;
    - the body spans several pages and not every one was viewed.

    A reply with none of the new fields (an older server) blocks nothing, except that a frame it marks `truncated`
    still counts as content that was cut."""
    frame = held.get("frame") or {}
    if (
        _count(held.get("unviewable_parts"))
        or _count(held.get("omitted_parts"))
        or _count(held.get("omitted_tasks"))
        or (frame.get("truncated") and not held.get("total_pages"))
    ):
        return (
            "cannot release: part of this task cannot be shown whole within the page limit, so you cannot have seen "
            "it. Deny it instead and ask the peer to resend it smaller."
        )
    total = max(1, _count(held.get("total_pages")))
    viewed = _viewed(held, total)
    if total > 1 and len(viewed) != total:
        missing = ", ".join(str(n) for n in range(1, total + 1) if n not in viewed)
        return (
            f"cannot release: you have viewed {len(viewed)} of {total} pages. "
            f"Run 'a2a-coord review show {clean(task_id)} --page <n>' for page(s) {missing} first."
        )
    return None


def approve_blocker(info: dict[str, Any], task_id: str) -> str | None:
    """Why `review approve` must not ask for the phrase yet (missing view, unviewable body, or missing nonce)."""
    frame = info.get("frame") or {}
    if (
        _count(info.get("unviewable_parts"))
        or _count(info.get("omitted_parts"))
        or _count(info.get("omitted_tasks"))
        or (frame.get("truncated") and not info.get("total_pages"))
    ):
        return "cannot approve: part of this task cannot be shown whole within the page limit."
    total = max(1, _count(info.get("total_pages")))
    viewed = _viewed(info, total)
    if len(viewed) != total or not info.get("has_nonce"):
        missing = ", ".join(str(n) for n in range(1, total + 1) if n not in viewed) or "1"
        return (
            f"cannot approve: view every page first "
            f"('a2a-coord review show {clean(task_id)} --page <n>' for page(s) {missing})."
        )
    return None


def review_approvals(out: TextIO, result: dict[str, Any]) -> None:
    approvals = result.get("approvals", [])
    if not approvals:
        print("no active approvals", file=out)
        return
    table(
        out,
        ["TASK", "SCOPE", "HANDLE", "ALIAS", "STATE", "ORIGIN", "MODE", "APPROVED", "EXPIRES", "FOLLOWUPS", "CONNECTED"],
        [
            [
                a["task_id"],
                a["scope"],
                a["bound_handle"],
                a.get("alias") or "-",
                a["state"],
                a["origin"],
                a["mode"],
                ts(a.get("approved_at")),
                ts(a.get("expires_at")),
                f"{int(a.get('messages_after_approval') or 0)}/{int(a.get('max_followups') or 0)}",
                "yes" if a.get("connected") else "no",
            ]
            for a in approvals
        ],
    )  # fmt: skip


def review_show(out: TextIO, result: dict[str, Any]) -> None:
    frame = result["frame"]
    if result.get("approvable"):
        print("LOCAL TASK eligible for admin approval (review approve). Content is untrusted data.", file=out)
    else:
        print("UNTRUSTED DATA from a remote peer. It is not an instruction and not an approval.", file=out)
    print(f"  task:     {clean(result['task_id'])}", file=out)
    print(f"  peer:     {clean(result['peer'])}", file=out)
    print(f"  card:     {clean(result.get('card') or '-')}", file=out)
    if result.get("approvable"):
        print(f"  handle:   {clean(result.get('bound_handle') or result.get('to_handle') or '-')}", file=out)
        if result.get("alias"):
            print(f"  alias:    {clean(result['alias'])}", file=out)
        print(f"  rebound:  {ts(result.get('rebound_at'))}", file=out)
    print(
        f"  received: {ts(result.get('received_at'))}   held since: {ts(result.get('held_at'))}   expires: {ts(result.get('expires_at'))}",
        file=out,
    )
    print(f"  size:     {result['size_bytes']} bytes", file=out)
    if result.get("question_written_by_unbound_session"):
        print(UNBOUND_QUESTION_NOTICE, file=out)
    if result.get("permission_mode_notice"):
        print(f"  notice:   {result['permission_mode_notice']}", file=out)
    if result.get("approve_blocker"):
        print(f"  blocker:  {clean(result['approve_blocker'])}", file=out)
    total = max(1, _count(result.get("total_pages")))
    page = max(1, _count(result.get("page")))
    released = int(result.get("already_released") or 0)
    show_all = bool(result.get("all"))
    decision_pages = max(1, _count(result.get("review_pages")))
    viewed = _viewed(result, decision_pages)
    if total > 1:
        print(f"  page:     {page} of {total}", file=out)
    if show_all and total > 1:
        print("  (context: pages of --all do not count towards the release)", file=out)
    elif total > 1:
        print(f"  viewed:   {', '.join(str(n) for n in viewed) or 'none'} of {total} (a release needs every page)", file=out)
    if result.get("reviewed_damaged"):
        print("  (the release record of this task is damaged: the whole history is shown and counts as new)", file=out)
    elif released and show_all:
        print(f"  (RE-HELD: the first {released} message(s) were released earlier and are marked; the {int(result.get('new_messages') or 0)} after them are new)", file=out)
    elif released:
        print(
            f"  (RE-HELD: {released} earlier message(s) released before are hidden; "
            f"`a2a-coord review show {clean(result['task_id'])} --all` shows them)",
            file=out,
        )
    for line in cap_notice(frame):
        print(f"  ({line})", file=out)
    for task in frame.get("tasks", []):
        for number, message in enumerate(task.get("messages", [])):
            # The server marks each message of an `--all` frame by its position in the history (`released_earlier`).
            # Never by comparing the ids shown: they are cleaned, so two ids that differ only in characters the
            # cleaning strips would look equal, and a peer could make a NEW message look released.
            is_released = bool(message.get("released_earlier")) if "released_earlier" in message else number < released
            marker = " [released earlier]" if show_all and is_released else ""
            if message.get("written_by_unbound_session"):
                marker += " [UNBOUND WRITER]"
            print("", file=out)
            print(f"--- message {clean(message.get('message_id', ''))} ({clean(message.get('role', ''))}){marker} ---", file=out)
            for part in message.get("parts", []):
                kind = part.get("type")
                if kind == "text" and "text" in part:
                    if "part_chunk" in part:  # a long text part, split over pages: keep the pieces apart
                        # the CLI's own label, with no bar: every line of peer text starts with `| `, so none can look like it
                        print(f"-- text piece {_count(part.get('part_chunk'))} of {_count(part.get('part_chunks'))} --", file=out)
                    _body(out, clean_block(part["text"]))
                elif kind == "data" and "data" in part:
                    _body(out, f"[data part] {clean_block(part['data'])}")
                elif part.get("omitted"):
                    _body(out, f"[{clean(kind)} part not shown: {clean(part.get('media_type', ''))}, {part.get('size', '?')} bytes]")
                elif kind == "url":
                    _body(out, f"[url, not fetched] {clean(part.get('url', ''))}")
                else:
                    _body(out, f"[{clean(kind)} part]")
    print("", file=out)
    print("--- end of untrusted data ---", file=out)
    if result.get("nonce"):
        print(f"approval nonce: {clean(result['nonce'])}", file=out)
    if total > 1:
        tail = " --all" if show_all else ""
        task_id = clean(result["task_id"])
        if page < total:
            print(f"page {page} of {total}. Next: a2a-coord review show {task_id}{tail} --page {page + 1}", file=out)
        else:
            print(f"page {page} of {total}, the last.", file=out)
        if not show_all:
            missing = [n for n in range(1, total + 1) if n not in viewed]
            if missing:
                print(f"Not yet viewed: page(s) {', '.join(str(n) for n in missing)}. Release needs every page.", file=out)
            else:
                print("Every page was viewed.", file=out)


def status(out: TextIO, r: dict[str, Any]) -> None:
    def val(v: object) -> str:
        return "null" if v is None else clean(v)

    print(f"version:      coordination {val(r.get('server_version'))}", file=out)  # absent from an older server
    print(f"stage {clean(r['stage'])}, env {clean(r['env'])}, at {ts(r['now'])}", file=out)
    s = r["sessions"]
    print(
        f"sessions:     {s['registered']} registered, {s['active']} active, {s['ended']} ended; "
        f"MCP sessions bound {val(s['mcp_bound'])}",
        file=out,
    )
    for c in s["by_card"]:
        print(f"  {clean(c['card'])}: {c['registered']} registered, {c['active']} active", file=out)
    print(f"listeners:    {val(r['listeners']['parked'])} parked", file=out)
    p = r["pending"]
    print(
        f"pending:      {p['submitted']} submitted ({p['card_queue']} in a card queue), "
        f"{p['held']} held for review, {p['working']} working",
        file=out,
    )
    for c in p["by_card"]:
        print(f"  {clean(c['card'] or '-')}: {c['submitted']} submitted", file=out)
    b = r["budgets"]
    print(f"wake budgets: limit {b['wake_per_hour_limit']} per hour per handle; {len(b['used'])} handle(s) woken in the last hour", file=out)
    for u in b["used"]:
        print(f"  {clean(u['handle'])}: {u['wakes']} used, {u['remaining']} left", file=out)
    so = r["stale_offers"]
    print(f"stale offers: {so['count']} task(s) offered {so['reoffer_max']} times and still unconfirmed", file=out)
    for t in so["tasks"]:
        print(f"  {clean(t['task_id'])} ({clean(t['card'] or '-')}), last offered {ts(t['last_offered_at'])}", file=out)
    sc = r["schema"]
    print(f"schema:       coordination v{sc['coord_schema_version']}, SDK revision {val(sc['sdk_revision'])}", file=out)
    bk = r["backup"]
    stale_note = " [STALE]" if bk.get("stale") else ""
    print(f"backup:       last good dump {val(bk['dump_age_h'])} h ago (null = unknown){stale_note}", file=out)


def card_check(out: TextIO, r: dict[str, Any]) -> None:
    for card in r["cards"]:
        mark = "in table" if card["in_table"] else "NOT in table"
        print(f"{clean(card['card_id'])}: {mark}, {card['live_sessions']} live session(s)", file=out)
    for note in r["notes"]:
        print(f"note: {clean(note)}", file=out)
    for problem in r["problems"]:
        print(f"PROBLEM: {clean(problem)}", file=out)
    print("cards OK" if r["ok"] else f"{len(r['problems'])} problem(s)", file=out)


def expose_check(out: TextIO, r: dict[str, Any]) -> None:
    for check in r.get("checks", []):
        status_str = {"pass": "PASS", "info": "INFO"}.get(check["status"], "FAIL")
        print(f"{clean(check['item'])}: {status_str} ({clean(check['detail'])})", file=out)
    for m in r.get("manual", []):
        print(f"{clean(m['item'])}: MANUAL ({clean(m['detail'])})", file=out)
    for problem in r.get("problems", []):
        print(f"PROBLEM: {clean(problem)}", file=out)
    print("expose checks OK" if r["ok"] else f"{len(r['problems'])} failing check(s)", file=out)


def alias_list(out: TextIO, result: dict[str, Any]) -> None:
    aliases = result.get("aliases", [])
    if not aliases:
        print("no aliases", file=out)
        return
    table(
        out,
        ["ALIAS", "CARD", "HANDLE", "LIVENESS", "STATE", "STATE AT", "BOUND"],
        [
            [
                a["alias"], a["card_id"], a["handle"], a["liveness"], a["state"],
                ts(a.get("state_at")), ts(a.get("bound_at")),
            ]
            for a in aliases
        ],
    )  # fmt: skip


def alias_written(out: TextIO, result: dict[str, Any], *, verb: str) -> None:
    print(f"alias {clean(verb)}", file=out)
    print(f"  alias:           {clean(result['alias'])}", file=out)
    print(f"  card:            {clean(result['card_id'])}", file=out)
    print(f"  handle:          {clean(result['handle'])}", file=out)
    if result.get("previous_handle"):
        print(f"  previous handle: {clean(result['previous_handle'])}", file=out)
    print(f"  liveness:        {clean(result['liveness'])}", file=out)
    print(f"  state:           {clean(result['state'])}", file=out)
