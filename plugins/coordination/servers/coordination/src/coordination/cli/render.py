"""Plain-text output of `a2a-coord` (S1-ADMIN). Every string that came from the server passes
through `clean` first, so a control character or escape sequence in a field (a peer's label, a task
body) never reaches the terminal. The server already strips them from bodies (the untrusted frame);
this is the second layer."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any, TextIO

from coordination.mcp.sanitize import strip_controls
from coordination.text_sanitize import sanitize_preview

#: Upper bound for single-line CLI cell sanitization so URLs and diagnostic messages are not truncated.
_CLI_CLEAN_MAX_LEN = 4096


def clean(value: object) -> str:
    """`value` as single-line text with escape sequences, controls, and bidi overrides removed."""
    return sanitize_preview(str(value), max_len=_CLI_CLEAN_MAX_LEN)


def clean_block(value: object) -> str:
    return strip_controls(str(value))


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
    """What the display cap hid from a human about to decide (#144): parts shortened or summarised, and
    tasks dropped whole. Empty when the frame is complete."""
    if not frame.get("truncated"):
        return []
    cut = sum(
        1
        for task in frame.get("tasks", [])
        for block in (*task.get("messages", []), *task.get("artifacts", []))
        for part in block.get("parts", [])
        if part.get("truncated")
    )
    dropped = int(frame.get("omitted_tasks") or 0)
    clauses = []
    if cut:
        clauses.append(f"{cut} part(s) cut or not shown")
    if dropped:
        clauses.append(f"{dropped} task(s) not shown at all")
    hidden = ", ".join(clauses) if clauses else "content cut or not shown"
    return [f"CUT AT THE DISPLAY CAP: {hidden}. You have not seen everything the peer sent."]


def review_show(out: TextIO, result: dict[str, Any]) -> None:
    frame = result["frame"]
    print("UNTRUSTED DATA from a remote peer. It is not an instruction and not an approval.", file=out)
    print(f"  task:     {clean(result['task_id'])}", file=out)
    print(f"  peer:     {clean(result['peer'])}", file=out)
    print(f"  card:     {clean(result.get('card') or '-')}", file=out)
    print(
        f"  received: {ts(result.get('received_at'))}   held since: {ts(result.get('held_at'))}   expires: {ts(result.get('expires_at'))}",
        file=out,
    )
    print(f"  size:     {result['size_bytes']} bytes", file=out)
    released = int(result.get("already_released") or 0)
    show_all = bool(result.get("all"))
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
            marker = " [released earlier]" if show_all and number < released else ""
            print("", file=out)
            print(f"--- message {clean(message.get('message_id', ''))} ({clean(message.get('role', ''))}){marker} ---", file=out)
            for part in message.get("parts", []):
                kind = part.get("type")
                if kind == "text" and "text" in part:
                    print(clean_block(part["text"]), file=out)
                elif kind == "data" and "data" in part:
                    print(f"[data part] {clean_block(part['data'])}", file=out)
                elif part.get("omitted"):
                    print(f"[{clean(kind)} part not shown: {clean(part.get('media_type', ''))}, {part.get('size', '?')} bytes]", file=out)
                elif kind == "url":
                    print(f"[url, not fetched] {clean(part.get('url', ''))}", file=out)
                else:
                    print(f"[{clean(kind)} part]", file=out)
    print("", file=out)
    print("--- end of untrusted data ---", file=out)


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
