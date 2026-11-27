// Real Chrome -> isolated Vite -> production HTTP: 浏览器内批准/拒绝写操作。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const net = require("node:net");
const { spawn } = require("node:child_process");
const { chromium } = require("../../frontend/node_modules/playwright");

async function run() {
  const root = process.env.FASTCORE_INTEGRATION_ROOT;
  assert.ok(root && path.basename(root).startsWith("fastcore-integration-"));
  assert.ok(path.resolve(root).startsWith(path.resolve(os.tmpdir()) + path.sep));
  const apiPort = Number(process.argv[2]);
  assert.ok(Number.isInteger(apiPort) && apiPort > 1024 && apiPort <= 65535);
  const name = process.env.FASTCORE_APPROVAL_NAME;
  assert.ok(name, "FASTCORE_APPROVAL_NAME is required");
  const source = path.resolve(__dirname, "../../frontend");
  const frontend = path.join(root, "frontend");
  fs.cpSync(source, frontend, {
    recursive: true,
    filter: (file) => !/^(?:\.env.*|node_modules|dist|\.local|\.vitest|\.git)$/.test(path.basename(file)),
  });
  fs.symlinkSync(path.join(source, "node_modules"), path.join(frontend, "node_modules"), "dir");
  const port = await new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const selected = server.address().port;
      server.close(() => resolve(selected));
    });
  });
  const config = path.join(root, "vite-approval.mjs");
  fs.writeFileSync(config, `import base from ${JSON.stringify(path.join(frontend, "vite.config.ts"))};
export default (env) => {
  const config = base(env);
  config.envDir = ${JSON.stringify(frontend)};
  config.cacheDir = ${JSON.stringify(path.join(root, "vite-cache"))};
  config.server.open = false;
  config.server.proxy["/api/v1"].rewrite = (path) => path.replace(/^\\/api\\/v1/, "");
  return config;
};`);
  const log = fs.openSync(path.join(root, "approval-vite.log"), "w");
  const vite = spawn(process.execPath, [
    path.join(frontend, "node_modules/vite/bin/vite.js"), "--config", config,
    "--host", "127.0.0.1", "--port", String(port), "--strictPort",
  ], {
    cwd: frontend,
    env: {
      ...process.env, BROWSER: "none", VITE_API_BASE_URL: `http://127.0.0.1:${apiPort}`,
      VITE_APP_BASE_API: "/api/v1", VITE_APP_TITLE: "FastCore", VITE_APP_ENV: "development",
      VITE_PORT: String(port), VITE_BASE_URL: "/", VITE_VERSION: "approval-acceptance",
      VITE_MOCK_DEV_SERVER: "false",
    },
    stdio: ["ignore", log, log],
  });
  let browser;
  const errors = [];
  const requests = [];
  const results = {};
  try {
    for (let attempt = 0; attempt < 160; attempt++) {
      assert.equal(vite.exitCode, null, "Vite exited before readiness");
      try {
        if ((await fetch(`http://127.0.0.1:${port}`)).ok) break;
      } catch {}
      assert.ok(attempt < 159, "Vite readiness timed out");
      await new Promise((resolve) => setTimeout(resolve, 250));
    }
    browser = await chromium.launch({ channel: "chrome", headless: true });
    const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, timezoneId: "UTC" });
    page.setDefaultTimeout(30000);
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("response", (response) => {
      const url = new URL(response.url());
      if (url.pathname.startsWith("/api/v1/"))
        requests.push({ method: response.request().method(), path: url.pathname, status: response.status() });
    });
    await page.route("**/*", (route) => {
      const url = new URL(route.request().url());
      return ["127.0.0.1", "localhost"].includes(url.hostname) || ["data:", "blob:"].includes(url.protocol)
        ? route.continue() : route.abort();
    });
    await page.goto(`http://127.0.0.1:${port}`);
    await page.locator('input[name="username"]').fill("admin");
    await page.locator('input[name="password"]').fill("isolated-agent-acceptance");
    await page.locator('input[name="password"]').press("Enter");
    await page.locator(".home-workspace").waitFor();
    const skip = page.getByRole("button", { name: "跳过", exact: true });
    await skip.waitFor({ timeout: 3000 }).catch(() => {});
    if (await skip.isVisible()) await skip.click();
    const menu = page.locator(".el-menu-item").filter({ hasText: "AI 对话" });
    if (!(await menu.isVisible()))
      await page.locator(".el-sub-menu__title").filter({ hasText: "AI 知识库" }).click();
    await menu.click();
    const entry = page.getByRole("button", { name: /诊断 Agent|诊断任务/ });
    await entry.click();
    const drawer = page.getByRole("dialog", { name: "诊断 Agent", exact: true });
    await drawer.waitFor();
    await drawer.getByRole("textbox", { name: "诊断目标", exact: true }).fill(`浏览器审批：删除分类 ${name}`);
    const creation = page.waitForResponse((response) =>
      response.url().endsWith("/ai/agent/runs") && response.request().method() === "POST");
    await drawer.getByRole("button", { name: "开始诊断", exact: true }).click();
    const created = await (await creation).json();
    assert.equal(created.success, true, JSON.stringify(created));
    const card = drawer.locator(".agent-approval");
    await card.waitFor({ timeout: 30000 });
    const cardText = await card.innerText();
    assert.match(cardText, /写操作：删除分类/);
    assert.doesNotMatch(cardText, /demo_category_delete/, "界面不得暴露内部工具名");
    assert.match(cardText, new RegExp(`删除 1 个分类：「${name}」`));
    assert.match(cardText, /is_deleted/);
    assert.match(cardText, /影响对象：\d+/);
    assert.match(cardText, /等待你的批准/);
    assert.equal(await drawer.locator(".agent-approval button", { hasText: "批准执行" }).isEnabled(), true);
    results.beforeApproval = cardText;
    await drawer.screenshot({ path: path.join(root, "approval-browser-pending.png"), animations: "disabled" });
    const decision = page.waitForResponse((response) =>
      response.url().includes("/approvals/") && response.request().method() === "POST");
    await drawer.getByRole("button", { name: "批准执行", exact: true }).click();
    const decided = await (await decision).json();
    assert.equal(decided.success, true, JSON.stringify(decided));
    assert.equal(decided.data.status, "executed");
    await card.getByText("修改已执行", { exact: true }).waitFor({ timeout: 30000 });
    await drawer.locator(".agent-result").waitFor({ timeout: 45000 });
    assert.match(await drawer.locator(".agent-result").innerText(), /已按批准结果处理分类/);
    assert.equal(await drawer.locator(".agent-approval button", { hasText: "批准执行" }).count(), 0,
      "执行后不得再次显示批准按钮");
    results.afterApproval = await card.innerText();
    results.runId = created.data.run_id;
    await drawer.screenshot({ path: path.join(root, "approval-browser-executed.png"), animations: "disabled" });
    assert.deepEqual(errors, []);
    results.requests = requests;
    fs.writeFileSync(path.join(root, "approval-browser-results.json"), JSON.stringify(results, null, 2));
  } finally {
    if (browser) await browser.close();
    vite.kill("SIGTERM");
  }
}

run().catch((error) => {
  console.error(error);
  process.exit(1);
});
