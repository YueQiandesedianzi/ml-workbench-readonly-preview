// 只读工作台的界面自检：案例视图（桌面/移动端）、真实项目门禁视图、DOM 重叠审计。
//
// 用法：
//   python frontend/server.py 8766 --project tests/fixtures/mms_credit   # 另开一个终端
//   node scripts/_check_ui.mjs --url http://127.0.0.1:8766
//   node scripts/_check_ui.mjs --url http://127.0.0.1:8766 --shots      # 同时刷新 docs/assets 截图
//
// 只依赖 Node 内置能力与 Chrome（可用 CHROME_PATH 指定浏览器路径）；不需要 npm 包。
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { spawn } from "node:child_process";

const args = process.argv.slice(2);
const argValue = (name, fallback) => {
  const index = args.indexOf(name);
  return index >= 0 && args[index + 1] && !args[index + 1].startsWith("--") ? args[index + 1] : fallback;
};
const URL_BASE = argValue("--url", "http://127.0.0.1:8000").replace(/\/$/, "");
const WRITE_SHOTS = args.includes("--shots");
const SHOT_DIR = path.resolve(argValue("--out", path.join("docs", "assets")));
const EXPECT_GATE = args.includes("--require-gate");

const CHROME_CANDIDATES = [
  process.env.CHROME_PATH,
  ...[process.env.ProgramFiles, process.env["ProgramFiles(x86)"], process.env.LOCALAPPDATA]
    .filter(Boolean).map((directory) => path.join(directory, "Google", "Chrome", "Application", "chrome.exe")),
  "/usr/bin/google-chrome",
  "/usr/bin/google-chrome-stable",
  "/usr/bin/chromium",
  "/usr/bin/chromium-browser",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
].filter(Boolean);

async function findChrome() {
  for (const candidate of CHROME_CANDIDATES) {
    try { await fs.access(candidate); return candidate; } catch {}
  }
  throw new Error("未找到 Chrome；请用 CHROME_PATH 指定浏览器可执行文件。");
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const failures = [];
const assert = (condition, message) => { if (!condition) failures.push(message); };

// 页面内：收集“有直接文本”的可见元素并两两比较包围盒。
const OVERLAP_AUDIT = `(() => {
  const MIN_AREA = 12, MIN_RATIO = 0.10;
  const picked = [];
  for (const el of document.querySelectorAll("body *")) {
    const style = getComputedStyle(el);
    if (style.display === "none" || style.visibility !== "visible" || Number(style.opacity) === 0) continue;
    if (![...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim().length > 0)) continue;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 1 || rect.height <= 1) continue;
    if (rect.right < -40 || rect.bottom < -40 || rect.left > innerWidth + 40 || rect.top > innerHeight + 40) continue;
    picked.push({ el, rect, text: el.textContent.trim().replace(/\\s+/g, " ").slice(0, 34),
                  tag: el.tagName.toLowerCase() + (el.className ? "." + String(el.className).split(" ")[0] : "") });
  }
  const overlaps = [];
  for (let i = 0; i < picked.length; i++) {
    for (let j = i + 1; j < picked.length; j++) {
      const a = picked[i], b = picked[j];
      if (a.el.contains(b.el) || b.el.contains(a.el)) continue;
      const dx = Math.min(a.rect.right, b.rect.right) - Math.max(a.rect.left, b.rect.left);
      const dy = Math.min(a.rect.bottom, b.rect.bottom) - Math.max(a.rect.top, b.rect.top);
      if (dx <= 0 || dy <= 0) continue;
      const area = dx * dy;
      const ratio = area / Math.max(1, Math.min(a.rect.width * a.rect.height, b.rect.width * b.rect.height));
      if (area >= MIN_AREA && ratio >= MIN_RATIO) {
        overlaps.push({ a: a.tag, aText: a.text, b: b.tag, bText: b.text, area: Math.round(area), ratio: Number(ratio.toFixed(3)) });
      }
    }
  }
  const scrollable = (el) => {
    for (let node = el.parentElement; node && node !== document.body; node = node.parentElement) {
      const ox = getComputedStyle(node).overflowX;
      if (ox === "auto" || ox === "scroll") return true;
    }
    return false;
  };
  const pageWidth = document.documentElement.scrollWidth;
  const clipped = picked.filter((p) => !scrollable(p.el) && (p.rect.left < -1 || p.rect.right > pageWidth + 1))
    .map((p) => ({ tag: p.tag, text: p.text }));
  return { checked: picked.length, overlaps, clipped, viewport: [innerWidth, innerHeight], pageWidth };
})()`;

async function main() {
  const chrome = await findChrome();
  const profile = await fs.mkdtemp(path.join(os.tmpdir(), "ml-workbench-ui-"));
  const browser = spawn(chrome, ["--headless", "--disable-gpu", "--no-first-run", "--disable-extensions",
    "--hide-scrollbars", "--force-device-scale-factor=1", "--remote-debugging-port=0",
    "--user-data-dir=" + profile, "about:blank"], { stdio: "ignore" });
  let socket;
  const exceptions = [];
  try {
    let port = null;
    for (let i = 0; i < 120; i++) {
      try { port = (await fs.readFile(path.join(profile, "DevToolsActivePort"), "utf8")).split(/\r?\n/)[0].trim(); if (port) break; } catch {}
      await sleep(100);
    }
    if (!port) throw new Error("Chrome 未创建调试端口。");
    const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    const target = targets.find((item) => item.type === "page");
    socket = new WebSocket(target.webSocketDebuggerUrl);
    await new Promise((resolve, reject) => {
      socket.addEventListener("open", resolve, { once: true });
      socket.addEventListener("error", reject, { once: true });
    });
    socket.addEventListener("error", () => {});

    let nextId = 0;
    const pending = new Map();
    socket.addEventListener("message", ({ data }) => {
      const message = JSON.parse(data);
      if (message.id) {
        const request = pending.get(message.id);
        if (!request) return;
        pending.delete(message.id);
        clearTimeout(request.timer);
        if (message.error) request.reject(new Error(JSON.stringify(message.error)));
        else request.resolve(message.result);
      }
      if (message.method === "Runtime.exceptionThrown") {
        exceptions.push(message.params.exceptionDetails.exception?.description || message.params.exceptionDetails.text);
      }
    });
    const send = (method, params = {}) => new Promise((resolve, reject) => {
      const id = ++nextId;
      const timer = setTimeout(() => { pending.delete(id); reject(new Error("CDP 超时: " + method)); }, 20000);
      pending.set(id, { resolve, reject, timer });
      socket.send(JSON.stringify({ id, method, params }));
    });
    const evaluate = async (expression) => {
      const result = await send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
      if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
      return result.result.value;
    };
    const waitFor = async (expression, expected, tries = 150) => {
      for (let i = 0; i < tries; i++) {
        if (await evaluate(expression).catch(() => null) === expected) return true;
        await sleep(80);
      }
      return false;
    };
    const shot = async (name) => {
      if (!WRITE_SHOTS) return;
      const result = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: false });
      await fs.mkdir(SHOT_DIR, { recursive: true });
      await fs.writeFile(path.join(SHOT_DIR, name), Buffer.from(result.data, "base64"));
    };
    const caseHasRounds = "Boolean(document.querySelector('#rounds .round:not(.skel)'))";
    const goto = async (width, height, mobile) => {
      await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile });
      await send("Page.navigate", { url: URL_BASE + "/" });
      if (!await waitFor("document.querySelectorAll('.case-item').length", 6)) throw new Error("案例列表未就绪");
      if (!await waitFor(caseHasRounds, true)) throw new Error("案例内容未就绪");
    };

    await send("Page.enable");
    await send("Runtime.enable");

    // 1) 案例视图（桌面）
    await goto(1440, 1120, false);
    const desktop = await evaluate(`({
      title: document.querySelector('#caseTitle').textContent,
      cases: document.querySelectorAll('.case-item').length,
      stats: document.querySelectorAll('.stat').length,
      rounds: document.querySelectorAll('.round').length,
      events: document.querySelectorAll('.event-row').length,
      pageWidth: document.documentElement.scrollWidth, viewport: innerWidth
    })`);
    assert(desktop.title.includes("信贷"), "桌面默认案例应为信贷泄漏检测：" + desktop.title);
    assert(desktop.cases === 6 && desktop.stats === 4 && desktop.rounds === 4, "桌面案例/统计卡/轮次数量不符");
    assert(desktop.events === 36 && desktop.pageWidth <= desktop.viewport, "桌面事件数或横向溢出异常");
    await evaluate("document.querySelector('[data-metric=pr_auc]').click()");
    const metric = await evaluate("document.querySelector('.stat-value').textContent");
    assert(metric === "0.5302", "指标切换到 PR-AUC 后的最佳值不符：" + metric);
    await evaluate("document.querySelector('#toggleRounds').click()");
    assert(await evaluate("document.querySelectorAll('.round.is-expanded').length") === 4, "全部展开失败");
    await evaluate("document.querySelector('[data-filter=finding]').click()");
    const filtered = await evaluate("document.querySelector('#eventCount').textContent");
    assert(filtered === "8 / 36 条", "事件过滤计数不符：" + filtered);
    const desktopAudit = await evaluate(OVERLAP_AUDIT);
    assert(desktopAudit.overlaps.length === 0, "桌面视图存在文本重叠");
    assert(desktopAudit.clipped.length === 0, "桌面视图存在横向溢出");
    await shot("机器学习建模探索工作台-界面预览-桌面.png");

    // 2) 案例视图（移动端）
    await goto(390, 844, true);
    const mobile = await evaluate(`({
      options: document.querySelectorAll('#mobileCaseSelect option').length,
      bar: getComputedStyle(document.querySelector('.mobile-casebar')).display,
      pageWidth: document.documentElement.scrollWidth, bodyWidth: document.body.scrollWidth, viewport: innerWidth
    })`);
    assert(mobile.options === 6 && mobile.bar === "grid", "移动端案例选择条异常");
    assert(mobile.pageWidth <= mobile.viewport && mobile.bodyWidth <= mobile.viewport, "移动端横向溢出");
    const mobileAudit = await evaluate(OVERLAP_AUDIT);
    assert(mobileAudit.overlaps.length === 0, "移动端存在文本重叠");
    await shot("机器学习建模探索工作台-界面预览-移动端.png");

    // 3) 真实项目门禁视图（服务端需以 --project 启动）
    await goto(1440, 1200, false);
    const configured = await evaluate("fetch('/api/project').then(r => r.json()).then(d => Boolean(d.configured))");
    let gate = null;
    if (!configured) {
      if (EXPECT_GATE) assert(false, "服务端未配置 MMS 项目，门禁视图无法校验");
      else console.log("跳过门禁视图：服务端未以 --project 启动");
    } else {
      await evaluate("document.querySelector('#projectEntry').click()");
      if (!await waitFor("document.querySelectorAll('.gate-chip').length", 14)) throw new Error("门禁视图未渲染 14 个门禁");
      gate = await evaluate(`({
        chips: document.querySelectorAll('.gate-chip').length,
        current: document.querySelector('.gate-chip.gate-current .gate-code')?.textContent,
        validators: document.querySelectorAll('.validator').length,
        passed: [...document.querySelectorAll('.validator-state')].map((el) => el.textContent),
        artifacts: document.querySelectorAll('.artifact-table tbody tr').length,
        decisions: document.querySelectorAll('#gateDecisions li').length,
        hidden: document.querySelector('#stats').classList.contains('hidden')
      })`);
      assert(gate.current === "R6", "当前门禁应为 R6：" + gate.current);
      assert(gate.validators === 3 && gate.passed.every((text) => text.includes("0")), "三个校验脚本应全部退出 0");
      assert(gate.hidden && gate.decisions === 2, "门禁视图应隐藏案例面板并显示 2 条决策");
      const gateAudit = await evaluate(OVERLAP_AUDIT);
      assert(gateAudit.overlaps.length === 0, "门禁视图存在文本重叠");
      assert(gateAudit.clipped.length === 0, "门禁视图存在横向溢出");
      await shot("机器学习建模探索工作台-界面预览-门禁视图.png");
      await evaluate("document.querySelector('#backToCases').click()");
      if (!await waitFor(caseHasRounds + " && !document.querySelector('#stats').classList.contains('hidden')", true)) {
        throw new Error("门禁视图未返回案例");
      }
    }

    assert(exceptions.length === 0, "浏览器异常：" + exceptions.join(" | "));

    console.log(`案例视图（桌面）：${desktop.cases} 案例 / ${desktop.events} 事件 / 指标 ${metric} / 过滤 ${filtered} / 文本元素 ${desktopAudit.checked}，重叠 ${desktopAudit.overlaps.length}`);
    console.log(`案例视图（移动）：${mobile.options} 案例 / 文本元素 ${mobileAudit.checked}，重叠 ${mobileAudit.overlaps.length}，横向溢出 ${mobileAudit.clipped.length}`);
    if (gate) console.log(`门禁视图：${gate.chips} 门禁 / 当前 ${gate.current} / ${gate.validators} 校验器 / ${gate.artifacts} 工件 / ${gate.decisions} 决策`);
    console.log(WRITE_SHOTS ? `截图已写入 ${SHOT_DIR}` : "未写截图（加 --shots 可刷新 docs/assets）");
  } finally {
    if (socket) socket.close();
    if (browser.exitCode === null && browser.signalCode === null) {
      const exited = new Promise((resolve) => browser.once("exit", resolve));
      browser.kill();
      await exited;
    }
    const resolved = path.resolve(profile);
    if (!resolved.startsWith(path.join(os.tmpdir(), "ml-workbench-ui-"))) throw new Error("临时 profile 路径异常");
    // Chrome subprocesses can still write to the profile after the main process exits.
    await fs.rm(resolved, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
  }

  if (failures.length) {
    console.error("界面自检未通过：");
    for (const item of failures) console.error("  · " + item);
    process.exitCode = 1;
  } else {
    console.log("界面自检通过。");
  }
}

main().catch((error) => {
  console.error(error.stack || error);
  process.exitCode = 1;
});
