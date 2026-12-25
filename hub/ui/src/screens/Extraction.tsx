import { ArrowRight, RotateCw } from "lucide-react";
import { AlertBanner } from "../components/ui/alert-banner";
import { Button } from "../components/ui/button";
import { EmptyState } from "../components/ui/empty-state";
import { go, retry, useHub, type Doc, type Overview } from "../hub";
import { Card, CardTitle, DocList, Facts, FileButton, Name, NoModel, originalOf, Page, StatusBadge, SubsystemControl } from "../parts";
import { pickFiles } from "../pick";
import { stage } from "../status";

function Detail({ doc, data }: { doc: Doc; data: Overview }) {
  const { result } = doc;
  const working = doc.working.includes("extraction");
  return (
    <Card className="flex flex-col gap-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-lg font-semibold text-fg"><Name>{doc.name}</Name></h2>
          <div className="mt-1.5"><StatusBadge status={stage(doc, "extraction", data)} live /></div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <FileButton file={originalOf(doc)} label="Original PDF" />
          {doc.failed.includes("extraction") && <Button size="sm" variant="secondary" leadingIcon={<RotateCw strokeWidth={1.5} />} onClick={() => retry(doc.id)}>Retry</Button>}
          {doc.extraction === "OK" && <Button size="sm" variant="secondary" trailingIcon={<ArrowRight strokeWidth={1.5} />} onClick={() => go("reports", doc.id)}>Report</Button>}
        </div>
      </div>
      {result?.flags && (
        <AlertBanner variant={doc.extraction === "ERROR" ? "danger" : "warning"} title={doc.extraction === "ERROR" ? "Extraction failed" : "Check these against the PDF"}>
          <span className="whitespace-pre-wrap [overflow-wrap:anywhere]">{result.flags}</span>
          {doc.extraction === "FLAGGED" && <span className="mt-1 block">No report is drafted from a flagged document.</span>}
        </AlertBanner>
      )}
      {!result && <EmptyState className="mx-auto" size="sm" headingAs="h3" title={working ? "Reading this document" : "Nothing extracted"} description={working ? "The facts appear here when it is done." : "Press Retry to run it again."} />}
      {result && doc.extraction !== "ERROR" && (
        <>
          <Facts rows={[
            ["Project", result.project_name || "Not found"], ["Document type", result.doc_type || "Not found"],
            ["Report date", result.report_date || "Not found"], ["Confidence", result.confidence || "Not given"],
          ]} />
          {result.values.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <caption className="sr-only">Extracted values</caption>
                <thead><tr className="text-left text-[13px] text-fg-muted">
                  <th scope="col" className="pb-2 font-medium">Value</th><th scope="col" className="pb-2 text-right font-medium">Figure</th><th scope="col" className="pb-2 pl-3 font-medium">Unit</th>
                </tr></thead>
                <tbody>{result.values.map((v, i) => (
                  <tr key={i} className="border-t border-border">
                    <th scope="row" className="py-2.5 pr-4 text-left font-normal text-fg">{v.name}</th>
                    <td className="py-2.5 text-right font-medium tabular-nums text-fg">{v.value}</td>
                    <td className="w-24 py-2.5 pl-3 text-fg-muted">{v.unit}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          )}
        </>
      )}
    </Card>
  );
}

export function Extraction({ data }: { data: Overview }) {
  const { selected } = useHub();
  const docs = data.documents.toReversed();
  const doc = docs.find((d) => d.id === selected) ?? docs[0];
  return (
    <Page title="Extraction" text="The key facts of each PDF, checked in code after the model reads them." action={<SubsystemControl data={data} name="extraction" />}>
      <NoModel data={data} />
      {!doc
        ? <Card><EmptyState className="mx-auto" title="Nothing to extract yet" description="Add a PDF and its project, date and main figures show up here." primaryAction={{ label: "Add PDFs", onClick: pickFiles }} /></Card>
        : (
          <div className="grid items-start gap-5 lg:grid-cols-[280px_minmax(0,1fr)]">
            <Card className="!p-3"><div className="px-2 pt-2"><CardTitle>Documents</CardTitle></div>
              <DocList docs={docs} selected={doc.id} onSelect={(id) => go("extraction", id)} status={(d) => stage(d, "extraction", data)} /></Card>
            <Detail key={doc.id} doc={doc} data={data} />
          </div>
        )}
    </Page>
  );
}
