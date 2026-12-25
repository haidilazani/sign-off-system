import { ArrowUp, FileText, Plus } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Button } from "../components/ui/button";
import { EmptyState } from "../components/ui/empty-state";
import { Progress } from "../components/ui/progress";
import { Textarea } from "../components/ui/textarea";
import { ask, clearMessages, MAX_QUESTION, type Message, type Overview } from "../hub";
import { Card, CardTitle, Confirm, Name, NoModel, Page, StatusBadge, SubsystemControl, Time } from "../parts";
import { pickFiles } from "../pick";
import { stage, subsystem } from "../status";

function Bubble({ m }: { m: Message }) {
  const mine = m.role === "user";
  const tone = m.kind === "error" ? "bg-danger-soft" : m.kind === "warning" ? "bg-warning-soft" : mine ? "bg-select-soft" : "bg-subtle";
  const word = m.kind === "error" ? "Error" : m.kind === "warning" ? "Check this answer" : "";
  return (
    <li className={`max-w-[min(85%,65ch)] rounded-2xl px-4 py-3 ${tone} ${mine ? "self-end" : "self-start"}`}>
      <p className="text-[13px] text-fg-muted">{mine ? "You" : "Answer"} <Time at={m.created} />{word && <strong className="font-semibold text-fg">, {word.toLowerCase()}</strong>}</p>
      <p dir="auto" className="mt-1 whitespace-pre-wrap text-sm leading-6 text-fg [overflow-wrap:anywhere]">{m.text}</p>
    </li>
  );
}

function Thread({ data }: { data: Overview }) {
  const thread = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  const [behind, setBehind] = useState(false);
  const messages = data.messages.filter((m) => m.topic === "question");
  const last = messages.at(-1);
  const waiting = last?.role === "user";
  const s = subsystem(data, "guidelines");

  const toNewest = () => {
    thread.current?.scrollTo({ top: thread.current.scrollHeight });
    setBehind(false);
  };
  // Follows new messages only while the person is reading the newest ones
  useEffect(() => (pinned.current ? toNewest() : setBehind(true)), [last?.id]);
  useEffect(() => {
    const resized = new ResizeObserver(() => pinned.current && toNewest());
    resized.observe(thread.current!);
    return () => resized.disconnect();
  }, []);

  return (
    <div className="relative min-h-0 flex-1">
      <div ref={thread} role="log" aria-label="Questions and answers" tabIndex={0} className="h-full overflow-y-auto rounded-2xl pr-1 outline-none focus-visible:ring-2 focus-visible:ring-[var(--select)]"
        onScroll={(e) => {
          const t = e.currentTarget;
          pinned.current = t.scrollHeight - t.scrollTop - t.clientHeight < 60;
          if (pinned.current) setBehind(false);
        }}>
        {messages.length === 0
          ? <div className="grid h-full place-items-center"><EmptyState className="mx-auto" size="sm" headingAs="h3" title="Ask your documents" description="Answers name the document and page they came from. Open the page and check." /></div>
          : <ul className="flex flex-col gap-3">{messages.map((m) => <Bubble key={m.id} m={m} />)}</ul>}
        {waiting && s && (
          <div className="mt-3 max-w-[320px]">
            {s.state === "up" || s.state === "starting"
              ? <Progress indeterminate size="sm" label="Reading your documents" showValue={false} />
              : <p className="text-sm text-warning-text">Document Q&A is not running. Your question waits until you turn it on.</p>}
          </div>
        )}
      </div>
      {behind && <Button size="sm" variant="secondary" className="!absolute bottom-3 left-1/2 -translate-x-1/2" onClick={toNewest}>New messages</Button>}
    </div>
  );
}

function Composer() {
  const [text, setText] = useState("");
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const send = async () => {
    if (busy) return;
    if (!text.trim()) return setProblem("Type a question first.");
    setBusy(true);
    const reply = await ask(text.trim());
    setBusy(false);
    setProblem(reply.problem);
    if (!reply.problem) setText("");
  };
  return (
    <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); send(); }}>
      <Textarea className="flex-1" aria-label="Your question" placeholder="Ask a question about your documents" minRows={1} maxRows={8} maxLength={MAX_QUESTION} counter={text.length > MAX_QUESTION - 200}
        autoComplete="off" spellCheck={false} value={text} onValueChange={(v) => { setText(v); setProblem(""); }} error={problem || undefined}
        hint="Enter sends, Shift+Enter adds a line."
        onKeyDown={(e) => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            send();
          }
        }} />
      <Button type="submit" size="lg" loading={busy} leadingIcon={<ArrowUp strokeWidth={1.75} />} className="mb-7">Ask</Button>
    </form>
  );
}

export function Questions({ data }: { data: Overview }) {
  const asked = data.messages.some((m) => m.topic === "question");
  return (
    <Page title="Document Q&A" text="Ask in plain words. It answers only from the PDFs in your vault." action={<SubsystemControl data={data} name="guidelines" />}>
      <NoModel data={data} />
      <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_300px]">
        <Card className="flex h-[75dvh] min-h-[420px] lg:h-[calc(100dvh-220px)] flex-col gap-4">
          <CardTitle action={asked && (
            <Confirm trigger={<Button size="sm" variant="ghost">Clear history</Button>} title="Clear the history?" verb="Clear" onConfirm={clearMessages}
              text="Removes every message, question and answer, and all website research results. Documents and reports stay." />
          )}>Conversation</CardTitle>
          <Thread data={data} />
          <Composer />
        </Card>
        <Card>
          <CardTitle action={<Button size="sm" variant="secondary" leadingIcon={<Plus strokeWidth={1.5} />} onClick={pickFiles}>Add</Button>}>Sources</CardTitle>
          {data.documents.length === 0 && <p className="text-sm text-fg-muted">Add a PDF to have something to ask about.</p>}
          <ul className="flex flex-col gap-3">
            {data.documents.map((d) => (
              <li key={d.id} className="flex items-start gap-2.5">
                <FileText aria-hidden className="mt-0.5 size-4 shrink-0 text-fg-muted" strokeWidth={1.5} />
                <span className="min-w-0 flex-1 text-sm text-fg"><Name>{d.name}</Name></span>
                <StatusBadge status={stage(d, "guidelines", data)} />
              </li>
            ))}
          </ul>
        </Card>
      </div>
    </Page>
  );
}
