import { Files, FileText, Globe, LayoutDashboard, LockKeyhole, MessageSquareText, Table2, type LucideIcon } from "lucide-react";
import { MotionConfig } from "motion/react";
import { useEffect, useState } from "react";
import { AlertBanner } from "./components/ui/alert-banner";
import { Avatar } from "./components/ui/avatar";
import { Button } from "./components/ui/button";
import { Skeleton } from "./components/ui/skeleton";
import { ThemeToggle } from "./components/ui/theme-toggle";
import { Gate } from "./Gate";
import { addFiles, dismiss, go, lock, plural, removeDamaged, useHub, type Overview, type Screen, type SubsystemName } from "./hub";
import { Confirm } from "./parts";
import { Account } from "./screens/Account";
import { Dashboard } from "./screens/Dashboard";
import { Documents } from "./screens/Documents";
import { Extraction } from "./screens/Extraction";
import { Questions } from "./screens/Questions";
import { Reports } from "./screens/Reports";
import { Research } from "./screens/Research";
import { subsystem, subsystemStatus } from "./status";
import { setTheme, useTheme } from "./theme";

export const ICONS: Record<SubsystemName, LucideIcon> = { guidelines: MessageSquareText, extraction: Table2, reports: FileText, research: Globe };
const SCREENS: Record<Screen, (props: { data: Overview }) => React.ReactNode> = {
  dashboard: Dashboard, documents: Documents, guidelines: Questions, extraction: Extraction, reports: Reports, research: Research, account: Account,
};
const DOTS: Record<string, string> = { success: "bg-success", warning: "bg-warning", danger: "bg-danger", accent: "bg-select", neutral: "bg-track-strong" };

function NavButton({ screen, icon: Icon, label, count, dot, state }: {
  screen: Screen; icon: LucideIcon; label: string; count?: number; dot?: string; state?: string;
}) {
  const on = useHub().screen === screen;
  return (
    <button type="button" onClick={() => go(screen)} aria-current={on ? "page" : undefined}
      className={`flex h-10 shrink-0 items-center gap-2.5 rounded-xl px-3 text-sm font-medium outline-none transition-colors focus-visible:ring-2 focus-visible:ring-[var(--select)] lg:w-full ${on ? "bg-surface text-fg shadow-[var(--shadow-card)]" : "text-fg-muted hover:bg-muted hover:text-fg"}`}>
      <Icon aria-hidden className="size-5 shrink-0" strokeWidth={1.5} />
      <span className="flex-1 whitespace-nowrap text-left">{label}</span>
      {count ? <span className="text-[13px] tabular-nums text-fg-subtle">{count}</span> : null}
      {dot && <span aria-hidden className={`size-2 shrink-0 rounded-full ${dot}`} />}
      {state && <span className="sr-only">{state}</span>}
    </button>
  );
}

function Sidebar({ data }: { data: Overview | null }) {
  const theme = useTheme();
  const owner = data?.hub.account ?? "";
  return (
    <aside className="flex shrink-0 flex-col gap-3 border-b border-border p-3 lg:w-64 lg:border-b-0 lg:border-r lg:p-4">
      <div className="flex items-center gap-2.5 lg:px-1 lg:pb-2 lg:pt-1">
        <span className="grid size-9 shrink-0 place-items-center rounded-xl bg-inverse text-[var(--inverse-fg)]"><LockKeyhole aria-hidden className="size-[18px]" strokeWidth={1.75} /></span>
        <span className="flex-1 text-[15px] font-semibold text-fg">Secure hub</span>
        <ThemeToggle value={theme} onValueChange={setTheme} />
        <Button size="md" variant="secondary" className="lg:hidden" onClick={lock}>Lock</Button>
      </div>
      <nav aria-label="Screens" className="relative -mx-3 flex gap-1 overflow-x-auto px-3 py-0.5 lg:mx-0 lg:flex-1 lg:flex-col lg:overflow-visible lg:px-0">
        <NavButton screen="dashboard" icon={LayoutDashboard} label="Dashboard" />
        <NavButton screen="documents" icon={Files} label="Documents" count={data?.documents.length} />
        <p className="hidden px-3 pb-1 pt-4 text-[13px] text-fg-subtle lg:block">Subsystems</p>
        {(["guidelines", "extraction", "reports", "research"] as const).map((name) => {
          const s = data && subsystem(data, name);
          const status = s ? subsystemStatus(s) : null;
          return <NavButton key={name} screen={name} icon={ICONS[name]} label={s?.label ?? "Loading"} count={s?.queued} dot={DOTS[status?.tone ?? "neutral"]} state={status?.text} />;
        })}
        <button type="button" onClick={() => go("account")} className="shrink-0 rounded-xl px-3 text-sm font-medium text-fg-muted lg:hidden">Account</button>
      </nav>
      <div className="hidden flex-col gap-2 lg:flex">
        <button type="button" onClick={() => go("account")} className="flex min-w-0 items-center gap-2.5 rounded-xl p-2 text-left outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-[var(--select)]">
          <Avatar name={owner} size="sm" />
          <span className="min-w-0">
            <span className="block truncate text-sm font-medium text-fg"><bdi>{owner}</bdi></span>
            <span className="block text-[13px] leading-4 text-fg-subtle">Owner</span>
          </span>
        </button>
        <Button size="md" variant="secondary" className="w-full" leadingIcon={<LockKeyhole strokeWidth={1.5} />} onClick={lock}>Lock</Button>
      </div>
    </aside>
  );
}

function Notices() {
  const { data, connection, notices } = useHub();
  const damaged = data?.hub.damaged ?? 0;
  if (!connection && !notices.length && !damaged && data?.hub.audit_ok !== false) return null;
  return (
    <div className="mx-auto flex w-full max-w-[1200px] flex-col gap-2 px-4 pt-4 sm:px-6 lg:px-8">
      {connection && <AlertBanner variant="danger" title={connection} />}
      {data && !data.hub.audit_ok && <AlertBanner variant="danger" title="The audit log failed its check">Entries may have been changed or removed.</AlertBanner>}
      {damaged > 0 && (
        <div className="flex flex-wrap items-center gap-3">
          <AlertBanner className="min-w-[240px] flex-1" variant="danger" title={`${plural(damaged, "item")} in the vault can no longer be read`}>
            The files are damaged or were changed. If you have a backup of the vault folder, restore that instead of removing them.
          </AlertBanner>
          <Confirm trigger={<Button variant="secondary">Remove damaged items</Button>} title={`Delete ${plural(damaged, "damaged item")}?`}
            text="They are gone for good after this." verb="Delete" onConfirm={removeDamaged} />
        </div>
      )}
      {notices.map((n) => <AlertBanner key={n.id} variant={n.tone} title={n.text} dismissible onOpenChange={(open) => open || dismiss(n.id)} />)}
    </div>
  );
}

function Workspace() {
  const { data, screen } = useHub();
  const [dragging, setDragging] = useState(false);
  const Current = SCREENS[screen];

  // Without these the browser would open a dropped PDF instead of adding it.
  useEffect(() => {
    const over = (e: DragEvent) => {
      e.preventDefault();
      if (e.dataTransfer?.types.includes("Files")) setDragging(true);
    };
    const leave = (e: DragEvent) => !e.relatedTarget && setDragging(false);
    const drop = (e: DragEvent) => {
      e.preventDefault();
      setDragging(false);
      addFiles([...(e.dataTransfer?.files ?? [])]);
    };
    document.addEventListener("dragover", over);
    document.addEventListener("dragleave", leave);
    document.addEventListener("drop", drop);
    return () => {
      document.removeEventListener("dragover", over);
      document.removeEventListener("dragleave", leave);
      document.removeEventListener("drop", drop);
    };
  }, []);

  return (
    <div className="flex h-full flex-col lg:flex-row">
      <Sidebar data={data} />
      <main className="relative flex min-h-0 min-w-0 flex-1 flex-col overflow-y-auto">
        <Notices />
        {data ? <Current key={screen} data={data} /> : <div className="flex flex-col gap-4 p-4 sm:p-6 lg:p-8"><Skeleton shape="block" height={64} /><Skeleton shape="block" height={280} /></div>}
      </main>
      {dragging && (
        <p aria-hidden className="pointer-events-none fixed inset-3 z-50 grid place-items-center rounded-[20px] border-2 border-dashed border-[var(--select)] bg-select-soft/95 text-lg font-semibold text-select-text">
          Drop PDFs to add them to the vault
        </p>
      )}
    </div>
  );
}

export const App = () => <MotionConfig reducedMotion="user">{useHub().gate === "open" ? <Workspace /> : <Gate />}</MotionConfig>;
