const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const ts = require("typescript");
const { sourceAliases: aliases } = require("../build/sourceAliases.mjs");
const { test } = require("node:test");

const root = path.resolve(__dirname, "../src");
const graph = new Map();
function collect(directory) {
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    const file = path.join(directory, entry.name);
    if (entry.isDirectory()) collect(file);
    else if (/\.(ts|vue)$/.test(file) && !/(\.d\.ts|\.(spec|test)\.ts)$/.test(file))
      graph.set(file, []);
  }
}
collect(root);
test("每条 TypeScript 别名都能无歧义地映射为同一构建目录", () => {
  const { config } = ts.readConfigFile(path.join(root, "../tsconfig.json"), ts.sys.readFile);
  for (const [name, targets] of Object.entries(config.compilerOptions.paths)) {
    assert.equal(targets.length, 1, name);
    assert.match(name, /^@[\w-]*(\/\*)?$/);
    assert.match(targets[0], /^\.\/src(\/[\w-]+)*(\/\*)?$/);
    assert.equal(name.endsWith("/*"), targets[0].endsWith("/*"));
    assert.equal(
      aliases[name.split("/")[0]],
      path.resolve(__dirname, "..", targets[0].split("/*")[0])
    );
  }
});
const barrelImports = [];
for (const [file, edges] of graph) {
  let source = fs.readFileSync(file, "utf8");
  if (file.endsWith(".vue"))
    source = [...source.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g)]
      .map((match) => match[1])
      .join("\n");
  const ast = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true);
  for (const node of ast.statements) {
    if (
      !(ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) ||
      !node.moduleSpecifier ||
      node.importClause?.isTypeOnly ||
      node.isTypeOnly
    )
      continue;
    const name = node.moduleSpecifier.text;
    if (
      ["@utils", "@/utils"].includes(name) &&
      (file.startsWith(`${root}/api/`) || file.startsWith(`${root}/utils/`))
    )
      barrelImports.push(path.relative(root, file));
    let target;
    if (name.startsWith(".")) target = path.resolve(path.dirname(file), name);
    else
      for (const [prefix, directory] of Object.entries(aliases)) {
        if (name === prefix || name.startsWith(`${prefix}/`)) {
          target = directory + name.slice(prefix.length);
          break;
        }
      }
    if (!target) continue;
    const resolved = [target, `${target}.ts`, `${target}.vue`, `${target}/index.ts`].find(
      (candidate) => graph.has(candidate)
    );
    if (resolved) edges.push(resolved);
  }
}

test("API and utility internals import concrete modules instead of the utility barrel", () => {
  assert.deepEqual(barrelImports, []);
});

test("static imports reachable from utilities do not form circular dependencies", () => {
  const visited = new Set();
  const active = new Set();
  const stack = [];
  function visit(file) {
    assert.equal(
      active.has(file),
      false,
      `Import cycle: ${[...stack, file].map((item) => path.relative(root, item)).join(" -> ")}`
    );
    if (visited.has(file)) return;
    active.add(file);
    stack.push(file);
    for (const dependency of graph.get(file)) visit(dependency);
    stack.pop();
    active.delete(file);
    visited.add(file);
  }
  for (const file of graph.keys()) if (file.startsWith(`${root}/utils/`)) visit(file);
});

const LAYER_RULES = [
  { layer: "api", banned: ["views", "store", "router", "components", "hooks"] },
  { layer: "store", banned: ["views", "components"] },
];

function layerViolations({ layer, banned }) {
  const violations = [];
  for (const [file, dependencies] of graph) {
    if (!file.startsWith(`${root}/${layer}/`)) continue;
    for (const dependency of dependencies) {
      const target = path.relative(root, dependency).split(path.sep)[0];
      if (banned.includes(target))
        violations.push(`${path.relative(root, file)} -> ${path.relative(root, dependency)}`);
    }
  }
  return violations;
}

for (const rule of LAYER_RULES) {
  test(`${rule.layer} 层不依赖 ${rule.banned.join("/")}`, () => {
    assert.deepEqual(
      layerViolations(rule),
      [],
      "依赖方向只能自上而下，见 docs/ARCHITECTURE_GOVERNANCE.md"
    );
  });
}
