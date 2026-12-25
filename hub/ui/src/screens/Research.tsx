import { Globe, Search } from "lucide-react";
import { useState } from "react";
import { AlertBanner } from "../components/ui/alert-banner";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { CopyButton } from "../components/ui/copy-button";
import { EmptyState } from "../components/ui/empty-state";
import { Input } from "../components/ui/input";
import { Progress } from "../components/ui/progress";
import { plural, research, type Overview, type Prospect } from "../hub";
import { Card, Page, SubsystemControl, Time } from "../parts";
import { subsystem } from "../status";

const SIGNALS = [["hiring", "Hiring"], ["project", "Projects"], ["software", "Software"], ["team_size", "Team size"]] as const;

function Draft({ label, text }: { label: string; text: string }) {
  return (
    <div className="flex items-start gap-2 rounded-xl bg-subtle px-3 py-2.5">
      <div className="min-w-0 flex-1">
        <p className="text-[13px] text-fg-muted">{label}</p>
        <p className="whitespace-pre-wrap text-sm text-fg [overflow-wrap:anywhere]">{text}</p>
      </div>
      <CopyButton size="sm" value={text} aria-label={`Copy ${label.toLowerCase()}`} />
    </div>
  );
}

function Result({ p }: { p: Prospect }) {
  const { row } = p;
  // One line per signal; the address on the same line number is its source
  const signals = SIGNALS.flatMap(([key, label]) => row[key] && row[key] !== "Not stated"
    ? row[key].split("\n").map((text, i) => ({ label, text, url: (row[`${key}_url`] ?? "").split("\n")[i] ?? "" })) : []);
  return (
    <li>
      <Card className="flex flex-col gap-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="text-lg font-semibold text-fg [overflow-wrap:anywhere]"><bdi>{row.company || p.url}</bdi></h2>
            <p className="mt-0.5 text-[13px] text-fg-subtle [overflow-wrap:anywhere]">{p.url}, <Time at={p.created} /></p>
          </div>
          <div className="flex flex-wrap gap-2">
            {row.fit_score && <Badge>Fit {row.fit_score}</Badge>}
            <Badge tone={row.status === "Needs approval" ? "accent" : "warning"} dot>{row.status}</Badge>
          </div>
        </div>
        {row.fit_reason && <p className="text-sm text-fg-muted">{row.fit_reason}</p>}
        {(row.subject || row.opening) && <div className="flex flex-col gap-2">{row.subject && <Draft label="Draft subject" text={row.subject} />}{row.opening && <Draft label="Draft opening" text={row.opening} />}</div>}
        {signals.length > 0 && (
          <ul className="flex flex-col">
            {signals.map((s, i) => (
              <li key={i} className="grid gap-x-4 gap-y-0.5 border-t border-border py-2.5 text-sm sm:grid-cols-[96px_minmax(0,1fr)]">
                <span className="text-fg-muted">{s.label}</span>
                {/* The source is text, not a link: opening it would leave this page for a site it read */}
                <span className="text-fg [overflow-wrap:anywhere]">{s.text}{s.url && <span className="block text-[13px] text-fg-subtle">{s.url}</span>}</span>
              </li>
            ))}
          </ul>
        )}
        {row.note && <p className="text-sm text-fg-muted [overflow-wrap:anywhere]">{row.note}</p>}
        <p className="text-[13px] text-fg-subtle">Nothing was sent to anyone.{p.skipped.length ? ` ${plural(p.skipped.length, "page")} skipped.` : ""}</p>
      </Card>
    </li>
  );
}

export function Research({ data }: { data: Overview }) {
  const [url, setUrl] = useState("");
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const on = data.hub.research_internet;
  const queued = subsystem(data, "research")?.queued ?? 0;
  const errors = data.messages.filter((m) => m.topic === "research" && m.kind === "error").slice(-1);
  const send = async () => {
    if (busy || !on) return;
    const address = url.trim();
    if (!address) return setProblem("Enter a website address first.");
    setBusy(true);
    const reply = await research(/^[a-z][a-z0-9+.-]*:\/\//i.test(address) ? address : `https://${address}`);
    setBusy(false);
    setProblem(reply.problem);
    if (!reply.problem) setUrl("");
  };
  return (
    <Page title="Prospect research" text="Reads a company's public website and drafts an opening line. You approve it, nothing is sent." action={<SubsystemControl data={data} name="research" />}>
      {!on && (
        <AlertBanner title="Research is off">
          It is the only part that uses the internet, so it starts off. To allow it, set RESEARCH_ALLOW_INTERNET=1 in hub/.env and restart the hub.
        </AlertBanner>
      )}
      <Card>
        <form noValidate className="flex flex-col gap-3 sm:flex-row sm:items-end" onSubmit={(e) => { e.preventDefault(); send(); }}>
          <Input className="flex-1" size="lg" label="Public website address" inputMode="url" placeholder="example.com" maxLength={2000} autoComplete="off" spellCheck={false} autoCapitalize="off"
            leadingIcon={<Globe strokeWidth={1.5} />} disabled={!on} value={url} onValueChange={(v) => { setUrl(v); setProblem(""); }} />
          <Button type="submit" size="lg" disabled={!on} loading={busy} leadingIcon={<Search strokeWidth={1.5} />}>Research</Button>
        </form>
        {problem && <p role="alert" className="mt-2 text-sm text-danger-text">{problem}</p>}
        <p className="mt-3 text-[13px] text-fg-subtle">Keep confidential details out of the address.</p>
      </Card>
      {queued > 0 && <Card className="!p-4"><Progress indeterminate label="Reading public pages" valueText={`${queued} in queue`} /></Card>}
      {errors.map((m) => <AlertBanner key={m.id} variant="danger" title="The last research failed">{m.text}</AlertBanner>)}
      {data.prospects.length === 0
        ? <Card><EmptyState className="mx-auto" size="sm" title="No companies yet" description="Results show each fact with the page it came from." /></Card>
        : <ul className="flex flex-col gap-4">{data.prospects.map((p) => <Result key={p.id} p={p} />)}</ul>}
    </Page>
  );
}
