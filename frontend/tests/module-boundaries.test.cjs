const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const ts = require("typescript");
const { parse } = require("@vue/compiler-sfc");
const { sourceAliases: aliases } = require("../build/sourceAliases.mjs");
const { test } = require("node:test");

const root = path.resolve(__dirname, "../src");
const graph = new Map();
function collect(directory) {
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    const file = path.join(directory, entry.name);
    if (entry.isDirectory()) collect(file);
    else if (/\.(tsx?|vue)$/.test(file) && !file.endsWith(".d.ts")) graph.set(file, []);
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
function* staticImports(file, source) {
  if (file.endsWith(".vue")) {
    const { descriptor, errors } = parse(source, { filename: file });
    assert.deepEqual(errors, [], file);
    const blocks = [descriptor.script, descriptor.scriptSetup].filter(Boolean);
    for (const block of blocks) {
      if (block.src) yield block.src;
      else yield* staticImports(`${file}.${block.lang || "js"}`, block.content);
    }
    return;
  }
  const ast = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true);
  for (const node of ast.statements) {
    if (
      !(ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) ||
      !node.moduleSpecifier ||
      node.importClause?.isTypeOnly ||
      node.isTypeOnly
    )
      continue;
    const specifiers = node.importClause?.namedBindings?.elements ?? node.exportClause?.elements;
    if (
      !node.importClause?.name &&
      specifiers?.length &&
      specifiers.every((item) => item.isTypeOnly)
    )
      continue;
    yield node.moduleSpecifier.text;
  }
}

test("Vue comments and explicit type-only specifiers are not module edges", () => {
  const source = `<!-- <script>import './sample'</script> --><script setup lang="ts">
    import { type Shape } from './types'; import { value, type Kind } from './mixed';
    export type { Result } from './result'; import './side-effect';</script>`;
  assert.deepEqual([...staticImports("sample.vue", source)], ["./mixed", "./side-effect"]);
  const tsx = `<script lang="tsx">const render = () => <div>{items.map(x => <b>{x}</b>)}</div>;
    import './peer';</script>`;
  assert.deepEqual([...staticImports("sample.vue", tsx)], ["./peer"]);
});

const barrelImports = [];
for (const [file, edges] of graph) {
  for (const name of staticImports(file, fs.readFileSync(file, "utf8"))) {
    if (
      ["@utils", "@/utils"].includes(name) &&
      ["api", "utils"].includes(path.relative(root, file).split(path.sep)[0])
    )
      barrelImports.push(path.relative(root, file));
    let target;
    if (name.startsWith(".")) target = path.resolve(path.dirname(file), name);
    else
      for (const [prefix, directory] of Object.entries(aliases)) {
        if (name === prefix || name.startsWith(`${prefix}/`)) {
          target = path.join(directory, name.slice(prefix.length));
          break;
        }
      }
    if (!target) continue;
    if (graph.has(target)) {
      edges.push(target);
      continue;
    }
    const resolved =
      ts.resolveModuleName(
        target,
        file,
        { moduleResolution: ts.ModuleResolutionKind.Bundler },
        ts.sys
      ).resolvedModule?.resolvedFileName ?? `${target}.vue`;
    const dependency = path.normalize(resolved);
    if (graph.has(dependency)) edges.push(dependency);
  }
}

test("API and utility internals import concrete modules instead of the utility barrel", () => {
  assert.deepEqual(barrelImports, []);
});

test("application modules do not form static import cycles", () => {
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
  for (const file of graph.keys()) visit(file);
});

const LAYER_RULES = [
  { layer: "api", banned: ["views", "store", "router", "components", "hooks"] },
  { layer: "store", banned: ["views", "components"] },
];

function layerViolations({ layer, banned }) {
  const violations = [];
  for (const [file, dependencies] of graph) {
    if (path.relative(root, file).split(path.sep)[0] !== layer) continue;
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
