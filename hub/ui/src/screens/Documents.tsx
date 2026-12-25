import { Plus, RotateCw, Trash2 } from "lucide-react";
import { useState } from "react";
import { AlertBanner } from "../components/ui/alert-banner";
import { Button } from "../components/ui/button";
import { EmptyState } from "../components/ui/empty-state";
import { FilterChips } from "../components/ui/filter-chips";
import { IconButton } from "../components/ui/icon-button";
import { Progress } from "../components/ui/progress";
import { dismissUpload, go, removeDocument, retry, size, useHub, type Doc, type Overview, type SubsystemName } from "../hub";
import { Card, Confirm, DOWNLOAD_NOTE, FileButton, Name, originalOf, Page, StatusBadge, Time } from "../parts";
import { pickFiles } from "../pick";
import { overall, stage } from "../status";

const STEPS = [["guidelines", "Questions"], ["extraction", "Extraction"], ["reports", "Report"]] as const;

function Uploads() {
  const { uploads } = useHub();
  if (!uploads.length) return null;
  return (
    <div aria-live="polite" className="flex flex-col gap-2">
      {uploads.map((u) => u.error
        ? <AlertBanner key={u.id} variant="danger" title={<><Name>{u.name}</Name> was not added</>} dismissible onOpenChange={(open) => open || dismissUpload(u.id)}>{u.error}</AlertBanner>
        : <Card key={u.id} className="!p-4"><Progress indeterminate size="sm" label={<Name>{u.name}</Name>} valueText={u.state === "waiting" ? "Waiting" : "Encrypting and storing"} /></Card>)}
    </div>
  );
}

function Row({ doc, data }: { doc: Doc; data: Overview }) {
  const open = (which: SubsystemName) => go(which, doc.id);
  return (
    <li>
      <Card className="flex flex-col gap-4">
        <div className="flex items-start gap-3">
          <div className="min-w-0 flex-1">
            <h2 className="text-[15px] font-semibold text-fg"><Name>{doc.name}</Name></h2>
            <p className="mt-0.5 text-[13px] text-fg-subtle">{size(doc.size)}, added <Time at={doc.uploaded} /></p>
          </div>
          {doc.failed.length > 0 && <Button size="sm" variant="secondary" leadingIcon={<RotateCw strokeWidth={1.5} />} onClick={() => retry(doc.id)}>Retry</Button>}
          <Confirm trigger={<IconButton size="sm" variant="ghost" aria-label={`Delete ${doc.name}`}><Trash2 strokeWidth={1.5} /></IconButton>} title="Delete this document?" verb="Delete"
            text="Its reports and the messages about it go too. This cannot be undone." onConfirm={() => removeDocument(doc.id)} />
        </div>
        <ol className="grid gap-2 sm:grid-cols-3">
          {STEPS.map(([which, label]) => (
            <li key={which}>
              <button type="button" onClick={() => open(which)} className="flex w-full items-center justify-between gap-2 rounded-xl bg-subtle px-3 py-2.5 text-left outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-[var(--select)]">
                <span className="text-[13px] font-medium text-fg">{label}</span>
                <StatusBadge status={stage(doc, which, data)} />
              </button>
            </li>
          ))}
        </ol>
        <div className="flex flex-wrap gap-2">
          <FileButton file={originalOf(doc)} label="Original PDF" />
          {doc.files.map((f) => <FileButton key={f.id} file={f} />)}
        </div>
      </Card>
    </li>
  );
}

export function Documents({ data }: { data: Overview }) {
  const [filter, setFilter] = useState<string[]>([]);
  const docs = data.documents.toReversed();
  const count = (kind: string) => docs.filter((d) => overall(d) === kind).length;
  const shown = docs.filter((d) => !filter.length || filter.includes(overall(d)));
  return (
    <Page title="Documents" text={`PDF only, up to 20 MB each. You can also drop files anywhere on this page. ${DOWNLOAD_NOTE}`}
      action={<Button size="lg" leadingIcon={<Plus strokeWidth={1.5} />} onClick={pickFiles}>Add PDFs</Button>}>
      <Uploads />
      {docs.length > 0 && (
        <FilterChips aria-label="Filter documents" value={filter} onValueChange={setFilter} allCount={docs.length} options={[
          { value: "working", label: "In progress", count: count("working") },
          { value: "attention", label: "Needs attention", count: count("attention") },
          { value: "done", label: "Done", count: count("done") },
        ]} />
      )}
      {docs.length === 0 && (
        <Card><EmptyState className="mx-auto" title="No documents yet" description="A PDF you add is encrypted, made searchable, and its key facts are extracted. If its checks pass, a report is drafted." primaryAction={{ label: "Add PDFs", onClick: pickFiles }} /></Card>
      )}
      {docs.length > 0 && shown.length === 0 && (
        <Card><EmptyState className="mx-auto" variant="no-results" title="No documents match" description="Choose another filter to see the rest." primaryAction={{ label: "Show all", onClick: () => setFilter([]) }} /></Card>
      )}
      <ul className="flex flex-col gap-4">{shown.map((d) => <Row key={d.id} doc={d} data={data} />)}</ul>
    </Page>
  );
}
