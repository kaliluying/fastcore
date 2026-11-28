import { expect, it } from "vitest";
import { DOCUMENT_ACCEPT, isSupportedDocument } from "./documentFormats";

it("accepts every advertised suffix on a filename, ignoring case", () => {
  for (const suffix of DOCUMENT_ACCEPT.split(",")) {
    expect(isSupportedDocument(`报告.v2${suffix.toUpperCase()}`)).toBe(true);
    expect(isSupportedDocument(suffix)).toBe(false);
  }
  for (const name of ["", "txt", "报告.pdf.exe", "报告.txt."]) {
    expect(isSupportedDocument(name)).toBe(false);
  }
});
