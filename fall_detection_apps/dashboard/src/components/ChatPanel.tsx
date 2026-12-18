// The data assistant (decided 18 Dec): staff ask questions about the elders' data, and a free NVIDIA Nemotron
// model answers with read-only lookups of the server's own dashboard API. Every answer lists what it looked at,
// with links to the pages that show the same data, so staff can check it.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router";
import { Bot, Loader2, MessageSquareText, Send, Trash2, X } from "lucide-react";
import { api, ApiError, type ChatLookup, type ChatMessage } from "@/api/client";
import { useElders } from "@/api/hooks";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { settings } from "@/lib/settings";
import { cn } from "@/lib/utils";

type Entry = ChatMessage & { used?: ChatLookup[]; seconds?: number; error?: boolean };

const SUGGESTIONS = [
  "Who needs a visit soonest, and why?",
  "How many false alarms were there this week, and for whom?",
  "Which elders had restless nights recently?",
  "Summarize Mei Lin's last 7 days.",
];

export function ChatPanel() {
  const [open, setOpen] = useState(false);
  const [entries, setEntries] = useState<Entry[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    listRef.current?.scrollTo({ top: listRef.current.scrollHeight, behavior: "smooth" });
  }, [entries, busy]);

  async function ask(question: string) {
    const q = question.trim();
    if (!q || busy) return;
    const history: Entry[] = [...entries, { role: "user", content: q }];
    setEntries(history);
    setText("");
    setBusy(true);
    try {
      const answer = await api.chat(history.filter((e) => !e.error).map(({ role, content }) => ({ role, content })));
      setEntries((now) => [...now, { role: "assistant", content: answer.reply, used: answer.used, seconds: answer.ms / 1000 }]);
    } catch (e) {
      const message = e instanceof ApiError ? e.message : "Something went wrong.";
      setEntries((now) => [...now, { role: "assistant", content: message, error: true }]);
    } finally {
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="no-print fixed right-6 bottom-6 z-50 inline-flex items-center gap-2 rounded-full bg-brand px-4 py-3 text-sm font-semibold text-white shadow-lg hover:bg-brand-ink focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:outline-none"
      >
        <MessageSquareText className="size-4" aria-hidden />
        Ask about the data
      </button>
    );
  }

  return (
    <section
      aria-label="Data assistant"
      className="no-print fixed right-6 bottom-6 z-50 flex h-[min(680px,calc(100vh-6rem))] w-[min(440px,calc(100vw-3rem))] flex-col overflow-hidden rounded-xl border bg-white shadow-2xl"
    >
      <header className="flex items-center gap-2 border-b bg-brand-soft px-4 py-2.5">
        <Bot className="size-5 text-brand" aria-hidden />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold">Data assistant</p>
          <p className="truncate text-[11px] text-muted-foreground">
            {settings.chat.model ?? "Nemotron"} · read-only · checks the same data as these pages
          </p>
        </div>
        {entries.length ? (
          <Button variant="ghost" size="icon" onClick={() => setEntries([])} disabled={busy} aria-label="Clear the conversation">
            <Trash2 className="size-4" aria-hidden />
          </Button>
        ) : null}
        <Button variant="ghost" size="icon" onClick={() => setOpen(false)} aria-label="Close the assistant">
          <X className="size-4" aria-hidden />
        </Button>
      </header>

      <div ref={listRef} className="flex-1 space-y-3 overflow-y-auto px-4 py-3" aria-live="polite">
        {!settings.chat.enabled ? (
          <p className="rounded-md bg-muted p-3 text-sm text-muted-foreground">
            The assistant is off. It needs <code>OPENROUTER_API_KEY</code> in <code>fall_detection_apps/.env</code> (and{" "}
            <code>CHAT_ENABLED</code> not false). Restart the server, then reload this page.
          </p>
        ) : entries.length === 0 ? (
          <div className="space-y-2">
            <p className="text-sm text-muted-foreground">
              Ask about the elders, their activity, nights, incidents and visits. Answers take 10–60 seconds. They can be
              wrong: check them with the links under each answer.
            </p>
            {SUGGESTIONS.map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => void ask(s)}
                className="block w-full rounded-md border px-3 py-2 text-left text-sm hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
              >
                {s}
              </button>
            ))}
          </div>
        ) : (
          entries.map((e, i) => <Bubble key={i} entry={e} />)
        )}
        {busy ? (
          <p className="inline-flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" aria-hidden />
            Looking it up…
          </p>
        ) : null}
      </div>

      <form
        className="flex items-end gap-2 border-t p-3"
        onSubmit={(ev) => {
          ev.preventDefault();
          void ask(text);
        }}
      >
        <Textarea
          value={text}
          onChange={(ev) => setText(ev.target.value)}
          onKeyDown={(ev) => {
            if (ev.key === "Enter" && !ev.shiftKey) {
              ev.preventDefault();
              void ask(text);
            }
          }}
          placeholder={settings.chat.enabled ? "Ask a question…" : "The assistant is off"}
          disabled={!settings.chat.enabled}
          maxLength={1000}
          className="max-h-32 min-h-10 resize-none"
          aria-label="Your question"
        />
        <Button type="submit" size="icon" disabled={busy || !text.trim() || !settings.chat.enabled} aria-label="Send">
          <Send className="size-4" aria-hidden />
        </Button>
      </form>
    </section>
  );
}

function Bubble({ entry: e }: { entry: Entry }) {
  if (e.role === "user") {
    return <p className="ml-8 rounded-lg bg-brand px-3 py-2 text-sm whitespace-pre-wrap text-white">{e.content}</p>;
  }
  return (
    <div className={cn("mr-4 rounded-lg px-3 py-2 text-sm", e.error ? "bg-red-50 text-status-critical" : "bg-muted")}>
      <PlainText text={e.content} />
      {e.used && e.used.length ? <Lookups used={e.used} seconds={e.seconds} /> : null}
    </div>
  );
}

/** The assistant writes plain text with "- " lists and **bold** (server/keplesafe/chat.py asks it to). */
function PlainText({ text }: { text: string }) {
  const blocks: ReactNode[] = [];
  let list: string[] = [];
  const flush = () => {
    if (list.length) {
      blocks.push(
        <ul key={blocks.length} className="my-1 list-disc space-y-0.5 pl-5">
          {list.map((item, i) => (
            <li key={i}>{bold(item)}</li>
          ))}
        </ul>,
      );
      list = [];
    }
  };
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    const item = /^([-*•]|\d+[.)])\s+(.*)$/.exec(line);
    if (item) {
      list.push(item[2]);
      continue;
    }
    flush();
    if (line) blocks.push(<p key={blocks.length} className="my-1">{bold(line.replace(/^#+\s*/, ""))}</p>);
  }
  flush();
  return <>{blocks}</>;
}

function bold(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
    part.startsWith("**") && part.endsWith("**") ? <strong key={i}>{part.slice(2, -2)}</strong> : part,
  );
}

const TOOL_WORDS: Record<string, string> = {
  list_elders: "all elders",
  elder_details: "details",
  elder_stats: "statistics",
  elder_nights: "nights",
  elder_movement: "movement",
  elder_incidents: "incidents",
  elder_visits: "visits",
  incident: "incident",
  open_incidents: "open incidents",
  analytics: "analytics",
  search_incidents: "incident search",
  counts_by_elder: "counts per elder",
  warning_signals: "warning signals",
};

function Lookups({ used, seconds }: { used: ChatLookup[]; seconds?: number }) {
  const elders = useElders();
  const name = (id: unknown) => elders.data?.find((x) => x.id === id)?.name ?? String(id);
  const seen = new Set<string>();
  const items = used
    .map((u) => {
      const words = TOOL_WORDS[u.tool] ?? u.tool;
      const elder = u.args.elder_id;
      const label = elder ? `${name(elder)}: ${words}` : u.tool === "incident" ? `incident ${u.args.incident_id}` : words;
      const to = elder ? `/elders/${elder}` : u.tool === "incident" ? `/incidents/${u.args.incident_id}`
        : ["analytics", "search_incidents", "counts_by_elder"].includes(u.tool) ? "/analytics" : "/";
      return { label, to };
    })
    .filter((x) => (seen.has(x.label) ? false : (seen.add(x.label), true)));
  return (
    <p className="mt-2 border-t pt-1.5 text-[11px] text-muted-foreground">
      Looked at:{" "}
      {items.map((x, i) => (
        <span key={x.label}>
          {i ? ", " : ""}
          <Link to={x.to} className="underline hover:text-foreground">
            {x.label}
          </Link>
        </span>
      ))}
      {seconds ? ` · ${Math.round(seconds)} s` : ""}
    </p>
  );
}
