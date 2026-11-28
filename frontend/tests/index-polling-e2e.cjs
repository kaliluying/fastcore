const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");
const { runAcceptance } = require("./ux-e2e.cjs");

async function run() {
  const frontend = "http://127.0.0.1:5179";
  const backend = "http://127.0.0.1:8009";
  const { artifacts } = await (await fetch(`${backend}/__ux_e2e/evidence`)).json();
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const page = await browser.newPage();
    const errors = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.route("**/*", (route) =>
      ["127.0.0.1", "localhost"].includes(new URL(route.request().url()).hostname)
        ? route.continue()
        : route.abort()
    );
    await page.goto(frontend);
    await page.locator('input[name="username"]').fill("admin");
    await page.locator('input[name="password"]').fill("admin123");
    const login = page.waitForResponse((response) => response.url().endsWith("/system/auth/login"));
    await page.locator('input[name="password"]').press("Enter");
    const token = (await (await login).json()).data.access_token;
    const api = async (endpoint, body) => {
      const result = await fetch(`${backend}/api/v1/ai/knowledge${endpoint}`, {
        method: body ? "POST" : "GET",
        headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      assert.equal(result.status, 200);
      const payload = await result.json();
      assert.equal(payload.code, 0);
      return payload.data;
    };
    await page
      .locator(".el-menu-item")
      .filter({ hasText: "AI 对话" })
      .waitFor({ state: "attached" });
    const skip = page.getByRole("button", { name: "跳过", exact: true });
    if (await skip.isVisible()) await skip.click();
    const base = await api("/create", { name: "索引轮询验收", is_enabled: true });
    const filename = "index-polling.txt";
    let baseReads = 0;
    let fileReads = 0;
    await page.route(/\/ai\/knowledge\/list\?/, async (route) => {
      const response = await route.fetch();
      const json = await response.json();
      const row = json.data.items.find((item) => item.id === base.id);
      if (row && ++baseReads === 1) row.indexing_document_count = 1;
      return route.fulfill({ response, json });
    });
    await page.goto(`${frontend}/#/ai/knowledge`);
    const baseRow = page.locator(".el-table__row").filter({ hasText: base.name }).first();
    await baseRow.getByText(/处理中\s*1/).waitFor();
    await baseRow.getByText(/处理中\s*0/).waitFor();
    assert.ok(baseReads >= 2);

    const options = Promise.withResolvers();
    let documentRequests = 0;
    await page.route("**/ai/knowledge/optionselect", async (route) => {
      await options.promise;
      return route.continue();
    });
    await page.route(/\/ai\/knowledge\/document\/list\?/, async (route) => {
      documentRequests++;
      const url = new URL(route.request().url());
      assert.equal(url.searchParams.get("knowledge_base_id"), String(base.id));
      const response = await route.fetch();
      const json = await response.json();
      const row = json.data.items.find((item) => item.file_name === filename);
      if (row && ++fileReads === 1)
        Object.assign(row, { index_status: "indexing", parse_status: "success" });
      return route.fulfill({ response, json });
    });
    const waitingForOptions = page.waitForRequest((request) =>
      request.url().endsWith("/ai/knowledge/optionselect")
    );
    await page.goto(`${frontend}/#/ai/document?knowledge_base_id=${base.id}&upload=1`);
    await waitingForOptions;
    const dialog = page.getByRole("dialog", { name: "上传文档", exact: true });
    assert.equal(await dialog.isVisible(), false);
    assert.equal(documentRequests, 0);
    const firstList = page.waitForResponse((response) =>
      new URL(response.url()).pathname.endsWith("/ai/knowledge/document/list")
    );
    options.resolve();
    const firstResponse = await firstList;
    assert.equal(firstResponse.status(), 200);
    assert.equal(
      new URL(firstResponse.url()).searchParams.get("knowledge_base_id"),
      String(base.id)
    );
    assert.equal((await firstResponse.json()).code, 0);
    await dialog.waitFor();
    assert.equal(documentRequests, 1);
    const uploaded = page.waitForResponse(
      (response) =>
        response.url().endsWith("/document/upload") && response.request().method() === "POST"
    );
    await dialog.locator('input[type="file"]').setInputFiles({
      name: filename,
      mimeType: "text/plain",
      buffer: Buffer.from("索引轮询验证资料"),
    });
    const payload = await (await uploaded).json();
    assert.equal(payload.code, 0);
    assert.equal(payload.data.knowledge_base_id, base.id);
    await dialog.waitFor({ state: "hidden" });
    const row = page.locator(".el-table__row").filter({ hasText: filename }).first();
    await row.getByText("正在索引", { exact: true }).waitFor();
    await row.getByText("可检索", { exact: true }).waitFor({ timeout: 25000 });
    assert.ok(fileReads >= 2);
    const stored = await api(`/document/list?knowledge_base_id=${base.id}&page_no=1&page_size=10`);
    assert.equal(stored.items.find((item) => item.id === payload.data.id)?.index_status, "success");
    assert.deepEqual(errors, []);
    fs.writeFileSync(
      path.join(artifacts, "index-polling-results.json"),
      JSON.stringify({
        passed: true,
        baseReads,
        fileReads,
        boundary:
          "Real Chrome, HTTP, TXT indexing and disposable SQL data. Only first pending states are injected; subsequent responses come from the local service.",
      })
    );
  } finally {
    await browser.close();
  }
}

runAcceptance(run).catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
