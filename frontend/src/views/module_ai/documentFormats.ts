import suffixes from "./documentFormats.json";

export const DOCUMENT_ACCEPT = suffixes.join(",");
export const DOCUMENT_FORMAT_LABEL = suffixes
  .map((suffix) => suffix.slice(1).toUpperCase())
  .join("、");

export function isSupportedDocument(filename: string): boolean {
  const dot = filename.lastIndexOf(".");
  return dot > 0 && suffixes.includes(filename.slice(dot).toLowerCase());
}
