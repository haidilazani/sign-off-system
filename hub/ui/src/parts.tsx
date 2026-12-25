import { Download, LoaderCircle } from "lucide-react";
import { useEffect, useRef, useState, type ReactElement, type ReactNode } from "react";
import { AlertBanner } from "./components/ui/alert-banner";
import { Badge } from "./components/ui/badge";
import { Button } from "./components/ui/button";
import { Popover } from "./components/ui/popover";
import { Switch } from "./components/ui/switch";
import { download, setRunning, type Doc, type Overview, type StoredFile, type SubsystemName } from "./hub";
import { isOn, offBySetting, subsystem, subsystemStatus, type Status } from "./status";

export const Card = ({ children, className = "" }: { children: ReactNode; className?: string }) => (
  <section className={`min-w-0 rounded-[20px] bg-surface p-5 shadow-[var(--shadow-card)] ${className}`}>{children}</section>
);

export const CardTitle = ({ children, action }: { children: ReactNode; action?: ReactNode }) => (
  <div className="mb-4 flex min-h-8 flex-wrap items-center justify-between gap-2">
    <h2 className="text-[15px] font-semibold text-fg">{children}</h2>
    {action}
  </div>
);

/** A name from outside. <bdi> keeps its writing direction from changing the text around it. */
export const Name = ({ children }: { children: string }) => <bdi className="[overflow-wrap:anywhere]">{children}</bdi>;

/** Without a model the subsystems run but cannot read anything. */
export const NoModel = ({ data }: { data: Overview }) => data.model.configured ? null : (
  <AlertBanner variant="warning" title="No local model is set up">
    Questions, extraction and reports need one. Install a model server such as Ollama, set PRIMARY_MODEL in hub/.env and restart the hub.
  </AlertBanner>
);

export const StatusBadge = ({ status, live }: { status: Status; live?: boolean }) => (
  <Badge tone={status.tone} dot live={live}>{status.text}</Badge>
);

export function Page({ title, text, action, children }: { title: string; text: ReactNode; action?: ReactNode; children: ReactNode }) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus({ preventScroll: true }), []); // so a screen reader announces the new screen
  return (
    <div className="mx-auto flex w-full max-w-[1200px] flex-col gap-5 p-4 sm:p-6 lg:p-8">
      <header className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
        <div className="min-w-0">
          <h1 ref={heading} tabIndex={-1} className="text-2xl font-semibold tracking-tight text-fg">{title}</h1>
          <p className="mt-1 max-w-[65ch] text-sm text-fg-muted">{text}</p>
        </div>
        {action}
      </header>
      {children}
    </div>
  );
}

export function SubsystemSwitch({ data, name, size }: { data: Overview; name: SubsystemName; size?: "sm" | "md" }) {
  const [busy, setBusy] = useState(false);
  const s = subsystem(data, name);
  if (!s) return null;
  // Ignored rather than disabled while it works: a disabled switch would lose the keyboard focus
  const toggle = async (on: boolean) => {
    if (busy) return;
    setBusy(true);
    await setRunning(name, on);
    setBusy(false);
  };
  return <Switch size={size} aria-label={`${s.label} on or off`} checked={isOn(s)} aria-busy={busy} disabled={offBySetting(s, data)} onCheckedChange={toggle} />;
}

/** The state and the on/off switch at the top of a subsystem's own screen. */
export function SubsystemControl({ data, name }: { data: Overview; name: SubsystemName }) {
  const s = subsystem(data, name);
  if (!s) return null;
  return (
    <div className="flex items-center gap-3 rounded-full bg-surface py-2 pl-4 pr-3 shadow-[var(--shadow-card)]">
      <span className="text-[13px] tabular-nums text-fg-muted">{s.queued ? `${s.queued} in queue` : "Queue empty"}</span>
      <StatusBadge status={subsystemStatus(s)} live />
      <SubsystemSwitch data={data} name={name} />
    </div>
  );
}

/** Deleting always asks first, next to the button that was pressed. */
export function Confirm({ trigger, title, text, verb, onConfirm }: {
  trigger: ReactElement<React.HTMLAttributes<HTMLElement>>; title: string; text: string; verb: string; onConfirm: () => Promise<unknown>;
}) {
  const [busy, setBusy] = useState(false);
  return (
    <Popover trigger={trigger} title={title} description={text} align="end" width={300} portal>
      {({ close }) => (
        <div className="mt-1 flex justify-end gap-2">
          <Button size="sm" variant="secondary" onClick={close}>Cancel</Button>
          <Button size="sm" variant="destructive" loading={busy} onClick={async () => {
            setBusy(true);
            await onConfirm();
            setBusy(false);
            close();
          }}>{verb}</Button>
        </div>
      )}
    </Popover>
  );
}

export function FileButton({ file, label }: { file: StoredFile; label?: string }) {
  const [busy, setBusy] = useState(false);
  return (
    <button type="button" aria-busy={busy} onClick={async () => {
      if (busy) return;
      setBusy(true);
      await download(file.id, file.name);
      setBusy(false);
    }} className="inline-flex min-h-8 max-w-full items-center gap-1.5 rounded-lg bg-subtle px-2.5 py-1 text-left text-[13px] text-fg outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-[var(--select)]">
      {busy ? <LoaderCircle aria-hidden className="size-4 shrink-0 motion-safe:animate-spin" strokeWidth={1.5} /> : <Download aria-hidden className="size-4 shrink-0" strokeWidth={1.5} />}
      <Name>{label ?? file.name}</Name>
    </button>
  );
}

export const originalOf = (doc: Doc): StoredFile => ({ id: doc.id, name: doc.name.replace(/(\.pdf)?$/i, ".pdf") });

export const DOWNLOAD_NOTE = "A downloaded file is no longer encrypted. Delete it when you are done.";

const today = new Intl.DateTimeFormat(undefined, { timeStyle: "short" });
const earlier = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });
export function when(seconds: number): string {
  const date = new Date(seconds * 1000);
  return (date.toDateString() === new Date().toDateString() ? today : earlier).format(date);
}
export const Time = ({ at }: { at: number }) => <time dateTime={new Date(at * 1000).toISOString()} className="tabular-nums">{when(at)}</time>;

/** Label and value pairs. */
export const Facts = ({ rows }: { rows: [string, ReactNode][] }) => (
  <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-6 gap-y-2.5 text-sm">
    {rows.map(([label, value]) => (
      <div key={label} className="contents">
        <dt className="text-fg-muted">{label}</dt>
        <dd className="text-right text-fg [overflow-wrap:anywhere]">{value}</dd>
      </div>
    ))}
  </dl>
);

/** The documents on the left of Extraction and Reports. */
export function DocList({ docs, selected, onSelect, status }: {
  docs: Doc[]; selected: string; onSelect: (id: string) => void; status: (doc: Doc) => Status;
}) {
  return (
    <ul className="flex flex-col gap-1">
      {docs.map((d) => (
        <li key={d.id}>
          <button type="button" aria-current={d.id === selected || undefined} onClick={() => onSelect(d.id)}
            className={`flex w-full flex-col items-start gap-1.5 rounded-xl px-3 py-2.5 text-left outline-none focus-visible:ring-2 focus-visible:ring-[var(--select)] ${d.id === selected ? "bg-select-soft" : "hover:bg-subtle"}`}>
            <span className="text-sm font-medium text-fg"><Name>{d.name}</Name></span>
            <StatusBadge status={status(d)} />
          </button>
        </li>
      ))}
    </ul>
  );
}
