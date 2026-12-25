import { addFiles } from "./hub";

/** Opens the file picker. The input is made fresh each time, so the same file can be picked twice. */
export function pickFiles() {
  const input = Object.assign(document.createElement("input"), { type: "file", multiple: true, accept: "application/pdf,.pdf" });
  input.addEventListener("change", () => addFiles([...(input.files ?? [])]));
  input.click();
}
