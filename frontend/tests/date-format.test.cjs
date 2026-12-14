/**
 * 日期格式字面量只能出现在 src/utils/common/index.ts。
 * 同一格式散落在组件里，改口径（如加时区）时必须逐个搜索，容易漏改。
 */
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const SRC = path.join(__dirname, "..", "src");
const OWNER = path.join("utils", "common", "index.ts");
const FORMATS = ["YYYY-MM-DD HH:mm:ss", "YYYY-MM-DD"];

function walk(dir, files = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) walk(full, files);
    else if (/\.(ts|vue)$/.test(entry.name) && !entry.name.includes(".spec.")) files.push(full);
  }
  return files;
}

test("日期格式常量只有一处定义", () => {
  const offenders = [];
  for (const file of walk(SRC)) {
    const relative = path.relative(SRC, file);
    if (relative === OWNER) continue;
    const source = fs.readFileSync(file, "utf8");
    const hits = FORMATS.filter((format) =>
      [`"${format}"`, `'${format}'`, `\`${format}\``].some((literal) => source.includes(literal))
    );
    if (hits.length) offenders.push(`${relative}: ${hits.join(", ")}`);
  }
  assert.deepEqual(offenders, [], "请改用 @/utils/common 的 DATE_FORMAT / DATE_TIME_FORMAT");
});

test("utils/common 导出两个格式常量", () => {
  const source = fs.readFileSync(path.join(SRC, OWNER), "utf8");
  assert.match(source, /export const DATE_TIME_FORMAT = "YYYY-MM-DD HH:mm:ss"/);
  assert.match(source, /export const DATE_FORMAT = "YYYY-MM-DD"/);
});
