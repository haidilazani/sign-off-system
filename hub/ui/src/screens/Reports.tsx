import { ArrowRight, RotateCw } from "lucide-react";
import { AlertBanner } from "../components/ui/alert-banner";
import { Button } from "../components/ui/button";
import { EmptyState } from "../components/ui/empty-state";
import { Progress } from "../components/ui/progress";
import { go, retry, useHub, type Doc, type Overview } from "../hub";
import { Card, CardTitle, DocList, DOWNLOAD_NOTE, FileButton, Name, Page, StatusBadge, SubsystemControl } from "../parts";
import { pickFiles } from "../pick";
import { stage } from "../status";

function Detail({ doc, data }: { doc: Doc; data: Overview }) {
  const held = !doc.report && (doc.extraction === "FLAGGED" || doc.extraction === "ERROR");
  const note = doc.result?.report_note;
  return (
    <Card className="flex flex-col gap-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-lg font-semibold text-fg"><Name>{doc.name}</Name></h2>
          <div className="mt-1.5"><StatusBadge status={stage(doc, "reports", data)} live /></div>
        </div>
        <div className="flex flex-wrap gap-2">
          {doc.failed.includes("reports") && <Button size="sm" variant="secondary" leadingIcon={<RotateCw strokeWidth={1.5} />} onClick={() => retry(doc.id)}>Retry</Button>}
          <Button size="sm" variant="secondary" trailingIcon={<ArrowRight strokeWidth={1.5} />} onClick={() => go("extraction", doc.id)}>Facts used</Button>
        </div>
      </div>
      {doc.working.includes("reports") && <Progress indeterminate label="Drafting and checking" showValue={false} />}
      {held && <AlertBanner variant="warning" title="No report was drafted">Extraction did not pass its checks. Look at the facts first.</AlertBanner>}
      {note && (
        <AlertBanner variant={doc.report === "Final" ? "success" : doc.report === "FAILED" ? "danger" : "warning"}
          title={doc.report === "Final" ? "Passed its checks" : doc.report === "FAILED" ? "Drafting failed" : "Read this before you use it"}>
          <span className="whitespace-pre-wrap [overflow-wrap:anywhere]">{note}</span>
        </AlertBanner>
      )}
      {doc.files.length > 0 && (
        <div>
          <h3 className="mb-2 text-sm font-semibold text-fg">Files</h3>
          <div className="flex flex-wrap gap-2">{doc.files.map((f) => <FileButton key={f.id} file={f} />)}</div>
          <p className="mt-3 text-[13px] text-fg-subtle">The Word file is the report. The .md file lists every check and its outcome. {DOWNLOAD_NOTE}</p>
        </div>
      )}
      {!held && !doc.report && !doc.working.length && <EmptyState className="mx-auto" size="sm" headingAs="h3" title="No report yet" description="A report is drafted as soon as extraction passes its checks." />}
    </Card>
  );
}

export function Reports({ data }: { data: Overview }) {
  const { selected } = useHub();
  const docs = data.documents.toReversed();
  const doc = docs.find((d) => d.id === selected) ?? docs[0];
  return (
    <Page title="Report drafter" text="Word reports drafted from extracted facts, then checked twice. You still read them before use." action={<SubsystemControl data={data} name="reports" />}>
      {!doc
        ? <Card><EmptyState className="mx-auto" title="No reports yet" description="Add a PDF. If its facts pass every check, a report is drafted here." primaryAction={{ label: "Add PDFs", onClick: pickFiles }} /></Card>
        : (
          <div className="grid items-start gap-5 lg:grid-cols-[280px_minmax(0,1fr)]">
            <Card className="!p-3"><div className="px-2 pt-2"><CardTitle>Documents</CardTitle></div>
              <DocList docs={docs} selected={doc.id} onSelect={(id) => go("reports", id)} status={(d) => stage(d, "reports", data)} /></Card>
            <Detail key={doc.id} doc={doc} data={data} />
          </div>
        )}
    </Page>
  );
}
