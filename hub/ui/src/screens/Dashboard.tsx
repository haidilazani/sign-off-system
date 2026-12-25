import { CircleAlert, CircleCheck, FileText, MessageSquareText, Plus, Server, TriangleAlert, Upload } from "lucide-react";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { EmptyState } from "../components/ui/empty-state";
import { RollingNumber } from "../components/ui/rolling-number";
import { Timeline, type TimelineEvent } from "../components/ui/timeline";
import { ICONS } from "../App";
import { clearMessages, go, plural, type Message, type Overview, type Screen, type Subsystem } from "../hub";
import { Card, CardTitle, Confirm, Facts, Name, NoModel, Page, StatusBadge, SubsystemSwitch, when } from "../parts";
import { pickFiles } from "../pick";
import { isOn, offBySetting, overall, subsystemStatus } from "../status";

const whole = (n: number) => String(Math.round(n));

function Tile({ label, value, note, to }: { label: string; value: number; note: string; to: Screen }) {
  return (
    <button type="button" onClick={() => go(to)} className="flex flex-col items-start rounded-[20px] bg-surface p-5 text-left shadow-[var(--shadow-card)] outline-none transition-colors hover:bg-subtle focus-visible:ring-2 focus-visible:ring-[var(--select)]">
      <span className="text-[13px] font-medium text-fg-muted">{label}</span>
      <span className="mt-2"><RollingNumber value={value} format={whole} delta={false} announce={false} /></span>
      <span className="mt-1 text-[13px] text-fg-subtle">{note}</span>
    </button>
  );
}

const DOES: Record<Subsystem["name"], string> = {
  guidelines: "Answers questions from your PDFs, with page numbers",
  extraction: "Pulls the key facts out of each PDF and checks them",
  reports: "Drafts a Word report and checks it twice",
  research: "Reads a company's public site and drafts an opening",
};

function Node({ data, s }: { data: Overview; s: Subsystem }) {
  const Icon = ICONS[s.name];
  return (
    <li className="relative flex flex-col gap-3 rounded-2xl bg-surface p-4 shadow-[var(--shadow-card)]">
      <div className="flex items-center gap-2.5">
        <Icon aria-hidden className="size-5 shrink-0 text-fg" strokeWidth={1.5} />
        <button type="button" onClick={() => go(s.name)} className="min-w-0 flex-1 rounded text-left text-sm font-semibold text-fg outline-none hover:underline focus-visible:ring-2 focus-visible:ring-[var(--select)]">{s.label}</button>
        <SubsystemSwitch data={data} name={s.name} />
      </div>
      <p className="text-[13px] leading-5 text-fg-muted">{DOES[s.name]}</p>
      <div className="mt-auto flex flex-wrap items-center gap-2">
        <StatusBadge status={subsystemStatus(s)} />
        {s.queued > 0 && <Badge tone="accent">{s.queued} in queue</Badge>}
      </div>
      {s.detail && <p className="text-[13px] text-warning-text">{s.detail}</p>}
      {offBySetting(s, data) && <p className="text-[13px] text-fg-subtle">Off in the settings file, because it needs the internet.</p>}
    </li>
  );
}

// The hub in the middle and a line to each subsystem. A line moves only while that subsystem has work.
function Star({ data }: { data: Overview }) {
  const ends = [[0, 25], [100, 25], [0, 75], [100, 75]];
  const lineOf = (s: Subsystem) => s.state === "up" ? "stroke-success" : s.state === "down" ? "stroke-danger" : "stroke-track-strong [stroke-dasharray:2_5]";
  return (
    <div className="grid gap-3 md:grid-cols-[minmax(0,1fr)_132px_minmax(0,1fr)] md:gap-0">
      <div className="relative order-first grid place-items-center md:order-none md:col-start-2 md:row-start-1">
        <svg aria-hidden viewBox="0 0 100 100" preserveAspectRatio="none" className="absolute inset-0 hidden size-full md:block">
          {data.subsystems.map((s, i) => (
            <line key={s.name} x1={50} y1={50} x2={ends[i][0]} y2={ends[i][1]} strokeWidth={2} vectorEffect="non-scaling-stroke"
              className={`${lineOf(s)} ${s.queued && s.state === "up" ? "bus-flow" : ""}`} />
          ))}
        </svg>
        <div className="relative flex items-center gap-2 rounded-2xl bg-inverse px-4 py-3 text-sm font-semibold text-[var(--inverse-fg)] md:flex-col md:py-4">
          <Server aria-hidden className="size-5" strokeWidth={1.5} />
          Hub
        </div>
      </div>
      {[0, 1].map((side) => (
        <ul key={side} className={`grid gap-3 md:row-start-1 md:auto-rows-fr md:gap-4 ${side ? "md:col-start-3" : "md:col-start-1"}`}>
          {data.subsystems.filter((_, i) => i % 2 === side).map((s) => <Node key={s.name} data={data} s={s} />)}
        </ul>
      ))}
    </div>
  );
}

function eventOf(m: Message, data: Overview): TimelineEvent {
  const [first, ...rest] = m.text.split("\n");
  const Icon = m.kind === "error" ? CircleAlert : m.kind === "warning" ? TriangleAlert : m.role === "user" ? (m.topic === "document" ? Upload : MessageSquareText) : m.files.length ? FileText : CircleCheck;
  const who = m.role === "user" ? "You" : data.subsystems.find((s) => s.name === m.source)?.label ?? "Hub";
  return {
    id: m.id, title: <Name>{first}</Name>, time: when(m.created), dateTime: new Date(m.created * 1000).toISOString(),
    icon: <Icon strokeWidth={1.5} />, tone: m.kind === "error" ? "danger" : m.kind === "warning" ? "warning" : "neutral",
    body: <span className="line-clamp-2">{who}{rest.length ? `. ${rest.filter(Boolean).join(", ")}` : ""}</span>,
  };
}

export function Dashboard({ data }: { data: Overview }) {
  const { documents, messages, hub, model, subsystems } = data;
  const attention = documents.filter((d) => overall(d) === "attention").length;
  const jobs = subsystems.reduce((n, s) => n + s.queued, 0);
  const names = (list: Subsystem[]) => `${list.map((s) => s.label).join(" and ")} ${list.length > 1 ? "are" : "is"}`;
  const off = subsystems.filter((s) => !isOn(s) && !offBySetting(s, data));
  const down = subsystems.filter((s) => s.state === "down");
  const text = [off.length && `${names(off)} off, so new work for ${off.length > 1 ? "them" : "it"} waits.`, down.length && `${names(down)} down and will restart by itself.`];
  const good = <CircleCheck strokeWidth={1.5} />, bad = <TriangleAlert strokeWidth={1.5} />;
  return (
    <Page title="Dashboard"
      text={text.filter(Boolean).join(" ") || "The hub and its subsystems at a glance."}
      action={<Button leadingIcon={<Plus strokeWidth={1.5} />} variant="primary" size="lg" onClick={pickFiles}>Add PDFs</Button>}>
      <NoModel data={data} />
      <div className="grid grid-cols-2 gap-3 sm:gap-4 lg:grid-cols-4">
        <Tile label="Documents" value={documents.length} note={`${documents.filter((d) => d.indexed).length} ready for questions`} to="documents" />
        <Tile label="Final reports" value={documents.filter((d) => d.report === "Final").length} note="Passed every check" to="reports" />
        <Tile label="Needs attention" value={attention} note={attention ? "Flagged, held or failed" : "Nothing to check"} to="documents" />
        <Tile label="Jobs in queue" value={jobs} note={jobs ? "Waiting or running" : "All caught up"} to="documents" />
      </div>
      <Card>
        <CardTitle>Subsystems</CardTitle>
        <Star data={data} />
        <p className="mt-4 text-[13px] text-fg-subtle">Each one runs separately. If one stops, its jobs wait and the others carry on.</p>
      </Card>
      <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_340px]">
        <Card>
          <CardTitle action={messages.length > 0 && (
            <Confirm trigger={<Button size="sm" variant="ghost">Clear history</Button>} title="Clear the history?" verb="Clear" onConfirm={clearMessages}
              text="Removes every message, question and answer, and all website research results. Documents and reports stay." />
          )}>Recent activity</CardTitle>
          {messages.length
            ? <Timeline aria-label="Recent activity" events={messages.slice(-30).reverse().map((m) => eventOf(m, data))} visible={6} />
            : <EmptyState className="mx-auto" size="sm" headingAs="h3" title="Nothing yet" description="Add a PDF and each step will show up here." primaryAction={{ label: "Add PDFs", onClick: pickFiles }} />}
        </Card>
        <Card>
          <CardTitle>Hub status</CardTitle>
          <Facts rows={[
            ["Local model", model.configured ? model.name : <Badge tone="warning" icon={bad}>Not set up</Badge>],
            ["OS sandbox", hub.sandbox ? <Badge tone="success" icon={good}>On</Badge> : <Badge tone="warning" icon={bad}>Off</Badge>],
            ["Audit log", hub.audit_ok ? <Badge tone="success" icon={good}>Intact</Badge> : <Badge tone="danger" icon={bad}>Broken</Badge>],
            ["Internet", hub.research_internet ? "Research only" : "Off"],
            ["Auto-lock", `After ${plural(hub.idle_lock_minutes, "idle minute")}`],
          ]} />
        </Card>
      </div>
    </Page>
  );
}
