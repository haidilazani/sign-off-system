// What a state means in words and colour, in one place, so every screen says the same.
import type { BadgeTone } from "./components/ui/badge";
import type { Doc, Overview, Subsystem, SubsystemName } from "./hub";

export interface Status { text: string; tone: BadgeTone }

export function subsystemStatus(s: Subsystem): Status {
  const known: Record<string, Status> = {
    up: { text: "Running", tone: "success" },
    starting: { text: "Starting", tone: "accent" },
    down: { text: "Down", tone: "danger" },
    stopped: { text: "Stopped", tone: "warning" },
    disabled: { text: "Off", tone: "neutral" },
  };
  return known[s.state] ?? { text: s.state, tone: "neutral" };
}

export const isOn = (s: Subsystem) => s.state !== "stopped" && s.state !== "disabled";

/** Research that is off in the settings file cannot be started from the page. */
export const offBySetting = (s: Subsystem, data: Overview) => s.name === "research" && !data.hub.research_internet;

export const subsystem = (data: Overview, name: SubsystemName) => data.subsystems.find((s) => s.name === name);

const EXTRACTION: Record<string, Status> = {
  OK: { text: "Checks passed", tone: "success" },
  FLAGGED: { text: "Check by hand", tone: "warning" },
  ERROR: { text: "Error", tone: "danger" },
};
const REPORT: Record<string, Status> = {
  Final: { text: "Final", tone: "success" },
  "Needs review": { text: "Needs review", tone: "warning" },
  FAILED: { text: "Failed", tone: "danger" },
};

/** One step of a document: reading it in, extracting its facts, or drafting its report. */
export function stage(doc: Doc, which: "guidelines" | "extraction" | "reports", data: Overview): Status {
  if (doc.working.includes(which)) {
    const worker = subsystem(data, which);
    return worker && worker.state !== "up"
      ? { text: `Waiting, ${subsystemStatus(worker).text.toLowerCase()}`, tone: "warning" }
      : { text: "In progress", tone: "accent" };
  }
  if (doc.failed.includes(which)) return { text: "Failed", tone: "danger" };
  if (which === "guidelines") return doc.indexed ? { text: "Ready", tone: "success" } : { text: "Not indexed", tone: "neutral" };
  if (which === "extraction") return EXTRACTION[doc.extraction ?? ""] ?? { text: "Not extracted", tone: "neutral" };
  const held = doc.extraction === "FLAGGED" || doc.extraction === "ERROR";
  return REPORT[doc.report ?? ""] ?? { text: held ? "Held back" : "Not drafted", tone: "neutral" };
}

export type Overall = "working" | "attention" | "done";
export function overall(doc: Doc): Overall {
  if (doc.working.length) return "working";
  const fine = !doc.failed.length && doc.extraction === "OK" && doc.report === "Final";
  return fine ? "done" : "attention";
}
