"use client";

// Ask Klinto: type a question about the run (or one case) and the model answers it by reading the
// same data the screens show. Read-only: it cannot approve, email or pause anything. The answer
// streams in as it is written (/ask/stream, JSON lines). The thread stays for the browser tab
// (sessionStorage), per run and case.

import { ArrowUp, SquarePen } from "lucide-react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import { type FormEvent, useEffect, useId, useRef, useState } from "react";
import { PixelIcon } from "@/components/pixel-icon";
import { cn } from "@/lib/utils";

type Turn = { role: "user" | "assistant"; text: string; tools?: string[] };
type ToolUse = { tool: string; input: Record<string, unknown> };
type Line =
  | { type: "tool"; tool: string }
  | { type: "text"; text: string }
  | { type: "done"; answer: string; tools: ToolUse[]; model: string }
  | { type: "error"; status: number; detail: string };

/** Longest wait for a whole answer before Ask gives up and says so. */
const ASK_TIMEOUT_MS = 60_000;

/** POSTs the question and calls onLine for each JSON line of the streamed answer. */
async function streamAsk(
  path: string,
  body: unknown,
  onLine: (l: Line) => void,
  signal: AbortSignal,
): Promise<void> {
  const res = await fetch(path, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(typeof data.detail === "string" ? data.detail : `${res.status} ${res.statusText}`);
  }
  const reader = res.body?.getReader();
  if (!reader) {
    for (const l of (await res.text()).split("\n")) if (l.trim()) onLine(JSON.parse(l) as Line);
    return;
  }
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    buf += decoder.decode(value, { stream: !done });
    const lines = buf.split("\n");
    buf = lines.pop() ?? "";
    for (const l of lines) if (l.trim()) onLine(JSON.parse(l) as Line);
    if (done) break;
  }
  if (buf.trim()) onLine(JSON.parse(buf) as Line);
}

const TOOL_LABEL: Record<string, string> = {
  run_overview: "run",
  list_cases: "cases",
  case_detail: "case",
  store_status: "stores",
  agent_activity: "agent log",
  insights: "insights",
  ads: "ads",
  sales_pulse: "sales",
};

const RUN_SUGGESTIONS = [
  "Summarise this run",
  "Why are stores running out?",
  "What is waiting for my approval?",
  "Which stores keep running out?",
];
const CASE_SUGGESTIONS = ["Why did this happen?", "What happens if I approve?", "Summarise this case"];

function seenLabel(tools: ToolUse[]): string[] {
  const out: string[] = [];
  for (const t of tools) {
    const base = TOOL_LABEL[t.tool] ?? t.tool;
    const label = t.tool === "case_detail" && t.input.case_id ? `case ${t.input.case_id}` : base;
    if (!out.includes(label)) out.push(label);
  }
  return out;
}

export function AskBox({ runId, caseId, className }: { runId: number; caseId?: number; className?: string }) {
  const key = `klinto-ask-${runId}-${caseId ?? "run"}`;
  // A question saved without its answer (the drawer closed or the page reloaded while it was
  // being answered) goes back into the box instead of sitting there unanswered.
  const [saved] = useState<{ turns: Turn[]; pending: string }>(() => {
    if (typeof window === "undefined") return { turns: [], pending: "" };
    try {
      const t = JSON.parse(sessionStorage.getItem(key) ?? "[]") as Turn[];
      const last = t.at(-1);
      return last?.role === "user" ? { turns: t.slice(0, -1), pending: last.text } : { turns: t, pending: "" };
    } catch {
      return { turns: [], pending: "" };
    }
  });
  const [turns, setTurns] = useState<Turn[]>(saved.turns);
  const [text, setText] = useState(saved.pending);
  const request = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // The answer as it streams in, and the lookups so far; replaced by the final turn when done.
  const [draft, setDraft] = useState<{ text: string; tools: string[] } | null>(null);
  const end = useRef<HTMLDivElement>(null);
  const inputId = useId();
  const reduced = useReducedMotion();

  useEffect(() => {
    sessionStorage.setItem(key, JSON.stringify(turns.slice(-20)));
    end.current?.scrollIntoView({
      block: "nearest",
      behavior: reduced ? "auto" : "smooth",
    });
  }, [turns, busy, draft?.text, key, reduced]);

  // Leaving the drawer cancels an answer still on its way.
  useEffect(() => () => request.current?.abort(), []);

  function newChat() {
    request.current?.abort();
    request.current = null;
    setTurns([]);
    setDraft(null);
    setBusy(false);
    setError(null);
    setText("");
    sessionStorage.removeItem(key);
  }

  async function send(question: string) {
    const q = question.trim();
    if (!q || busy) return;
    setError(null);
    setBusy(true);
    setText("");
    const history = turns.map(({ role, text }) => ({ role, text }));
    setTurns((t) => [...t, { role: "user", text: q }]);
    setDraft({ text: "", tools: [] });
    const ctrl = new AbortController();
    request.current = ctrl;
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      ctrl.abort();
    }, ASK_TIMEOUT_MS);
    try {
      let finished = false;
      await streamAsk(`/api/runs/${runId}/ask/stream`, { question: q, case_id: caseId ?? null, history }, (l) => {
        if (l.type === "text") setDraft((d) => ({ text: (d?.text ?? "") + l.text, tools: d?.tools ?? [] }));
        else if (l.type === "tool")
          setDraft((d) => {
            const label = TOOL_LABEL[l.tool] ?? l.tool;
            const tools = d?.tools ?? [];
            return { text: d?.text ?? "", tools: tools.includes(label) ? tools : [...tools, label] };
          });
        else if (l.type === "done") {
          finished = true;
          setTurns((t) => [...t, { role: "assistant", text: l.answer, tools: seenLabel(l.tools) }]);
        } else throw new Error(l.detail);
      }, ctrl.signal);
      if (!finished) throw new Error("Ask stopped before it finished. Try again.");
    } catch (e) {
      if (request.current !== ctrl) return; // New chat, or the drawer closed: nothing to show
      setError(
        timedOut
          ? "No answer after a minute. The server may be busy with the live run; try again."
          : e instanceof Error
            ? e.message
            : "Ask could not answer. Try again.",
      );
      setTurns((t) => (t.at(-1)?.role === "user" ? t.slice(0, -1) : t)); // give the question back
      setText(q);
    } finally {
      clearTimeout(timer);
      if (request.current === ctrl) {
        request.current = null;
        setDraft(null);
        setBusy(false);
      }
    }
  }

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    void send(text);
  };
  const suggestions = caseId ? CASE_SUGGESTIONS : RUN_SUGGESTIONS;

  return (
    <div className={cn("flex flex-col", className)}>
      {(turns.length > 0 || busy || error) && (
        <div className="mb-3 flex shrink-0 justify-end">
          <button
            type="button"
            onClick={newChat}
            className="inline-flex h-8 items-center gap-1.5 rounded-[8px] border border-hairline bg-white px-2.5 text-[13px] text-ink hover:bg-paper focus-visible:outline-2 focus-visible:outline-ink"
          >
            <SquarePen aria-hidden className="size-3.5" strokeWidth={2} />
            New chat
          </button>
        </div>
      )}
      <div className="min-h-0 flex-1 overflow-y-auto" tabIndex={turns.length ? 0 : undefined} aria-label="Questions and answers">
        {turns.length === 0 && (
          <div className="pb-3">
            <p className="text-[14px] leading-relaxed text-muted-foreground">
              {caseId
                ? "Ask about this case. Klinto looks the answer up in the case's data."
                : "Ask anything about this run, or have it summarised. Klinto looks the answer up in the run's data."}{" "}
              It can only read: approvals stay with you.
            </p>
            <ul className="mt-3 flex flex-wrap gap-2" aria-label="Try asking">
              {suggestions.map((s) => (
                <li key={s}>
                  <button
                    type="button"
                    onClick={() => void send(s)}
                    disabled={busy}
                    className="h-9 rounded-[8px] bg-sky px-3 text-[13px] text-ink hover:brightness-95 disabled:opacity-60"
                  >
                    {s}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}

        <ol className="space-y-3" aria-live="polite">
          <AnimatePresence initial={false}>
            {turns.map((t, i) => (
              <motion.li
                key={`${i}-${t.role}`}
                initial={reduced ? false : { opacity: 0, y: 8, scale: 0.98 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                transition={{ type: "spring", stiffness: 420, damping: 32 }}
                className={t.role === "user" ? "flex justify-end" : ""}
              >
                {t.role === "user" ? (
                  <p className="max-w-[85%] rounded-[14px] rounded-br-[4px] bg-ink px-3 py-2 text-[14px] text-[#F4F4F1]">
                    <span className="sr-only">You asked: </span>
                    {t.text}
                  </p>
                ) : (
                  <div className="rounded-[14px] rounded-bl-[4px] border border-hairline bg-white p-3">
                    <p className="sr-only">Klinto answered:</p>
                    <p className="whitespace-pre-line text-[14px] leading-relaxed">{t.text}</p>
                    {t.tools && t.tools.length > 0 && (
                      <p className="mt-2 text-[12px] text-muted-foreground">Looked at {t.tools.join(", ")}</p>
                    )}
                  </div>
                )}
              </motion.li>
            ))}
          </AnimatePresence>
          {busy && draft?.text ? (
            // Hidden from screen readers while it streams; the finished answer is announced once.
            <li aria-hidden className="rounded-[14px] rounded-bl-[4px] border border-hairline bg-white p-3">
              <p className="whitespace-pre-line text-[14px] leading-relaxed">
                {draft.text}
                <span className="caret ml-0.5 inline-block h-[1em] w-[2px] translate-y-[2px] bg-orange" />
              </p>
            </li>
          ) : (
            busy && (
              <li className="flex items-center gap-2 text-[13px] text-muted-foreground">
                <PixelIcon kind="think" color="#FF6B2C" size={12} />
                {draft?.tools.length ? `Looking at ${draft.tools.join(", ")}` : "Looking it up"}
              </li>
            )
          )}
        </ol>
        {error && (
          <p role="alert" className="mt-3 rounded-[10px] border border-hairline bg-paper p-3 text-[13px]">
            {error}
          </p>
        )}
        <div ref={end} />
      </div>

      <form onSubmit={onSubmit} className="mt-3 flex shrink-0 items-end gap-2">
        <label htmlFor={inputId} className="sr-only">
          {caseId ? "Ask about this case" : "Ask about this run"}
        </label>
        <textarea
          id={inputId}
          rows={1}
          value={text}
          maxLength={2000}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void send(text);
            }
          }}
          placeholder={caseId ? "Ask about this case…" : "Ask a question…"}
          className="max-h-32 min-h-10 flex-1 resize-none rounded-[10px] border border-hairline bg-white px-3 py-2 text-[14px] leading-6 text-ink [field-sizing:content] placeholder:text-muted-foreground focus-visible:outline-2 focus-visible:outline-ink"
        />
        <button
          type="submit"
          disabled={busy || !text.trim()}
          aria-label="Send question"
          className="grid size-10 shrink-0 place-items-center rounded-[10px] bg-orange text-ink disabled:opacity-50"
        >
          <ArrowUp aria-hidden className="size-4" strokeWidth={2.5} />
        </button>
      </form>
    </div>
  );
}
