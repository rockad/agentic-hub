#!/usr/bin/env node
/**
 * clarify-labels.mjs - hook entry points that keep the option letters and names of a clarify
 * question the same in the printed prose (`### Option A. <name>`) and in the question tool's
 * dialog (`Option A: <name>`) (issue #123).
 *
 * The comparison itself lives in clarify-common.mjs (parseProse, compareOptionsDetailed,
 * checkDialogLabels), shared with the offline checker; this file only reads the hook payload,
 * decides what is available to compare, enforces the deny budget and prints the answer.
 *
 * What can be checked, and where:
 *   - Dialog only (every harness): the labels must be `Option A:`, `Option B:`, ... in order, and
 *     the recommended option must be A. Needs no transcript.
 *   - Dialog against prose (Antigravity): Antigravity writes the reply to the transcript before a
 *     PreToolUse hook runs, so the hook can compare the printed headings with the labels.
 *     Claude Code writes the current turn to the transcript only after PreToolUse hooks finish
 *     (measured), so there it is checked offline by scripts/check-clarify-transcript.sh.
 *
 * Modes (stdin is the hook payload JSON):
 *   claude-pre        Claude Code PreToolUse on AskUserQuestion: dialog rules, deny on a violation.
 *   agy-pre           Antigravity PreToolUse on ask_question: dialog rules plus prose against dialog.
 *   --check-claude F  Offline: label problems of a Claude Code transcript (used by the checker).
 *
 * Both hooks fail open, and deny at most twice per question number and user prompt, so a model
 * that ignores the message cannot loop. Without a session or conversation id they do not deny.
 * Antigravity quirk (jev/antigravity/hook.ts): a PreToolUse hook that prints `{}` is treated as
 * a DENIAL; the pass-through is empty stdout and exit 0.
 */

import { readFileSync, appendFileSync, mkdirSync, realpathSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import { checkDialogLabels, compareOptionsDetailed, parseProse } from "./clarify-common.mjs";

const MAX_DENIALS = 2;
const QTAG_RE = /^\s*\[\s*(?:Question|Fork)\s+(\d+)\s+of\s+(\d+)\s*\]/i;

function str(v) {
  return typeof v === "string" ? v : "";
}

function isObj(v) {
  return v !== null && typeof v === "object" && !Array.isArray(v);
}

function questionsOf(raw) {
  if (Array.isArray(raw)) return raw;
  if (typeof raw === "string") {
    try {
      const p = JSON.parse(raw);
      return Array.isArray(p) ? p : [];
    } catch {
      return [];
    }
  }
  return [];
}

function questionTag(question) {
  const m = QTAG_RE.exec(str(question));
  return m ? { n: Number(m[1]), m: Number(m[2]) } : null;
}

function parseJsonLines(text) {
  const out = [];
  for (const line of str(text).split("\n")) {
    const t = line.trim();
    if (!t) continue;
    try {
      const o = JSON.parse(t);
      if (isObj(o)) out.push(o);
    } catch {
      /* skip */
    }
  }
  return out;
}

/** All problems of one question call as `{ kind, text }`; `proseText` may be empty. */
export function questionIssues(options, proseText, n, { live = true } = {}) {
  const issues = checkDialogLabels(options);
  if (issues.length > 0 || !proseText) return issues;
  // The live hooks deny only on high-confidence kinds: a printed option the picker drops is
  // reported offline, but not denied here (a model may deliberately offer fewer than it argued).
  issues.push(...compareOptionsDetailed(parseProse(proseText, n), options).why.filter((i) => !live || i.kind !== "dropped-option"));
  return issues;
}

/** The deny message, naming what is wrong and what to do about it. */
export function denyMessage(n, issues) {
  return (
    `clarify: the option labels of Question ${n} need fixing: ${issues.map((i) => i.text).join("; ")}. ` +
    "Decide the recommendation first so Option A is the recommended one, then make the printed " +
    "`### Option X.` headings and the dialog labels match letter for letter. If the labels change " +
    "now, reprint the full step with the corrected headings, then call the question tool again " +
    "(the question text stays the same); never relabel only in the dialog."
  );
}

/**
 * Deny at most MAX_DENIALS times per conversation, question number and user prompt. `prompt`
 * identifies the user prompt (a new /clarify, or a typed complaint, starts a fresh budget).
 * Returns false when there is no id to scope the budget to, or when it is used up.
 */
function denialBudgetLeft(id, n, prompt) {
  if (!id) return false;
  const dir = process.env.PLUGIN_DATA || process.env.CLAUDE_PLUGIN_DATA || process.env.TMPDIR || tmpdir();
  const safe = String(id).replace(/[^A-Za-z0-9_.-]/g, "_");
  const file = join(dir, `clarify-labels-${safe}.deny`);
  const key = `${n}:${prompt}`;
  let used = 0;
  try {
    used = readFileSync(file, "utf8").split("\n").filter((l) => l === key).length;
  } catch {
    used = 0;
  }
  if (used >= MAX_DENIALS) return false;
  try {
    mkdirSync(dir, { recursive: true });
    appendFileSync(file, `${key}\n`);
  } catch {
    return false;
  }
  return true;
}

/**
 * Printed prose of the current Antigravity reply: PLANNER_RESPONSE contents since the last user
 * input or answered question (Antigravity flushes the reply before PreToolUse runs), and the
 * number of user inputs so far (the prompt key for the deny budget).
 */
export function antigravityProse(transcriptText) {
  const events = parseJsonLines(transcriptText);
  let start = 0;
  let prompts = 0;
  for (let i = 0; i < events.length; i++) if (events[i].type === "USER_INPUT") prompts += 1;
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i];
    if (e.type === "USER_INPUT" || (e.type === "GENERIC" && /(?:^|\n)A\d+:/.test(str(e.content)))) {
      start = i + 1;
      break;
    }
  }
  const text = events
    .slice(start)
    .filter((e) => e.type === "PLANNER_RESPONSE")
    .map((e) => str(e.content))
    .join("\n");
  return { text, prompts };
}

/**
 * Offline check of a Claude Code transcript: for each AskUserQuestion call tagged
 * `[Question N of M]`, the dialog rules and the labels against the prose printed since the last
 * user entry. A call that a hook denied is skipped (the retry is judged instead). Returns
 * `{ lines, failed }` with one `FAIL ...` line per call that has a label problem; the line
 * number matches the `(line N)` of the checker's own PASS line for the same call.
 */
export function checkClaudeTranscriptLabels(transcriptText) {
  const lines = [];
  let failed = 0;
  let text = "";
  let pending = null;
  let lineNo = 0;
  const settle = (denied) => {
    if (pending === null) return;
    if (!denied) {
      const issues = questionIssues(pending.options, text, pending.n, { live: false });
      if (issues.length > 0) {
        failed += 1;
        lines.push(`FAIL Fork ${pending.n}/${pending.m}: option labels: ${issues.map((i) => i.text).join("; ")} (line ${pending.line})`);
      }
    }
    pending = null;
  };
  for (const e of parseJsonLines(transcriptText)) {
    lineNo += 1;
    if (e.type === "user") {
      const content = Array.isArray(e.message?.content) ? e.message.content : [];
      const denied = content.some(
        (c) => isObj(c) && c.type === "tool_result" && /hook error: clarify/.test(typeof c.content === "string" ? c.content : JSON.stringify(c.content ?? "")),
      );
      settle(denied);
      if (!denied) text = "";
    } else if (e.type === "assistant") {
      const content = Array.isArray(e.message?.content) ? e.message.content : [];
      for (const c of content) {
        if (!isObj(c)) continue;
        if (c.type === "text") text += `${str(c.text)}\n`;
        else if (c.type === "tool_use" && c.name === "AskUserQuestion") {
          const q = questionsOf(c.input?.questions)[0];
          const tag = questionTag(q?.question);
          if (tag) pending = { n: tag.n, m: tag.m, options: q.options, line: lineNo };
        }
      }
    }
  }
  settle(false);
  return { lines, failed };
}

function readStdin() {
  return new Promise((resolve, reject) => {
    const chunks = [];
    process.stdin.on("data", (c) => chunks.push(c));
    process.stdin.on("end", () => resolve(Buffer.concat(chunks).toString("utf8")));
    process.stdin.on("error", reject);
  });
}

async function runHook(mode) {
  let payload;
  try {
    payload = JSON.parse(await readStdin());
  } catch {
    return; // fail open: empty stdout, exit 0
  }
  if (!isObj(payload)) return;

  const claude = mode === "claude-pre";
  const q = claude ? questionsOf(payload.tool_input?.questions)[0] : questionsOf(payload.toolCall?.args?.questions)[0];
  const tag = questionTag(q?.question);
  if (!tag) return; // not a clarify question
  const id = claude ? str(payload.session_id) : str(payload.conversationId);

  let prose = "";
  let prompt = str(payload.prompt_id) || "p";
  if (!claude) {
    const tp = str(payload.transcriptPath) || str(payload.transcript_path);
    if (tp) {
      try {
        const res = antigravityProse(readFileSync(tp, "utf8"));
        prose = res.text;
        prompt = `u${res.prompts}`;
      } catch {
        prose = "";
      }
    }
  }

  const issues = questionIssues(q.options, prose, tag.n);
  if (issues.length === 0) return;
  if (!denialBudgetLeft(id, tag.n, prompt)) return;
  const reason = denyMessage(tag.n, issues);
  if (claude) {
    process.stdout.write(
      `${JSON.stringify({ hookSpecificOutput: { hookEventName: "PreToolUse", permissionDecision: "deny", permissionDecisionReason: reason } })}\n`,
    );
  } else {
    process.stdout.write(`${JSON.stringify({ decision: "deny", reason })}\n`);
  }
}

function isMainModule() {
  if (!process.argv[1]) return false;
  try {
    return import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href;
  } catch {
    return false;
  }
}

if (isMainModule()) {
  const [mode, arg] = process.argv.slice(2);
  if (mode === "claude-pre" || mode === "agy-pre") {
    try {
      await runHook(mode);
    } catch {
      /* fail open */
    }
    process.exit(0);
  } else if (mode === "--check-claude" && arg) {
    try {
      const res = checkClaudeTranscriptLabels(readFileSync(arg, "utf8"));
      process.stdout.write([...res.lines, `labelfailed=${res.failed}`].join("\n") + "\n");
      process.exit(0);
    } catch (err) {
      process.stderr.write(`error: ${err instanceof Error ? err.message : String(err)}\n`);
      process.exit(3);
    }
  } else {
    process.stderr.write("Usage: clarify-labels.mjs claude-pre|agy-pre < payload.json | --check-claude <transcript.jsonl>\n");
    process.exit(3);
  }
}
