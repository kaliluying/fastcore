const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");

// 浏览器保存文件的实现只允许存在一份：src/utils/common/index.ts 的 saveBlobDownload。
// 新增下载入口请复用该函数，避免各处自建 <a>、撤销时机与文件名处理再次分叉。
const sourceRoot = path.resolve(__dirname, "../src");
const canonical = path.join(sourceRoot, "utils/common/index.ts");

function collect(directory, found = []) {
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    const file = path.join(directory, entry.name);
    if (entry.isDirectory()) collect(file, found);
    else if (/\.(ts|vue)$/.test(file) && !/\.(spec|test)\.ts$/.test(file)) found.push(file);
  }
  return found;
}

test("blob 下载只有一份实现", () => {
  const offenders = collect(sourceRoot)
    .filter((file) => file !== canonical)
    .filter((file) => /createObjectURL/.test(fs.readFileSync(file, "utf8")))
    .map((file) => path.relative(sourceRoot, file));
  assert.deepEqual(offenders, [], `请复用 @utils 的 saveBlobDownload：${offenders.join(", ")}`);
});

test("saveBlobDownload / saveXlsxDownload 由 utils 统一导出", () => {
  const source = fs.readFileSync(canonical, "utf8");
  assert.match(source, /export function saveBlobDownload/);
  assert.match(source, /export function saveXlsxDownload/);
  assert.match(fs.readFileSync(path.join(sourceRoot, "utils/index.ts"), "utf8"), /\.\/common/);
});
