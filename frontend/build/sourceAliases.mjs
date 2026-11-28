import path from "node:path";
import ts from "typescript";
const { config, error } = ts.readConfigFile(
  path.resolve(import.meta.dirname, "../tsconfig.json"),
  ts.sys.readFile
);
if (error) throw new Error(ts.flattenDiagnosticMessageText(error.messageText, "\n"));

export const sourceAliases = Object.fromEntries(
  Object.entries(config.compilerOptions.paths).map(([name, [target]]) => [
    name.replace(/\/\*$/, ""),
    path.resolve(import.meta.dirname, "..", target.replace(/\/\*$/, "")),
  ])
);
