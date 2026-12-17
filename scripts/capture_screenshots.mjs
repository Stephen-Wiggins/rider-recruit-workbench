#!/usr/bin/env node
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";

const require = createRequire(import.meta.url);
const { chromium } = require("/Users/stephen/pachat-assets/clawhunt-1807-candidate-h5/web-h5/node_modules/playwright");

const WEB_URL = process.env.WEB_URL || "http://127.0.0.1:4173";
const OUT_DIR = path.resolve("docs/screenshots");
fs.mkdirSync(OUT_DIR, { recursive: true });

async function main() {
  const browser = await chromium.launch({
    executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await context.newPage();

  const consoleErrors = [];
  const pageErrors = [];
  const badResps = [];
  page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
  page.on("pageerror", (e) => pageErrors.push(String(e)));
  page.on("response", (r) => { if (r.status() >= 400 && !r.url().includes("favicon")) badResps.push(`${r.status()} ${r.url()}`); });

  // 1. Login page
  await page.goto(WEB_URL, { waitUntil: "networkidle" });
  await page.screenshot({ path: path.join(OUT_DIR, "01_login.png"), fullPage: true });

  // Login as 张敏 (EMP-1001)
  await page.getByRole("button", { name: /登录招聘工作台/ }).click();
  await page.waitForSelector("text=个人水印：", { timeout: 10000 });
  await page.waitForTimeout(600);

  // Verify personal watermark tag & masked phones
  const body1 = await page.evaluate(() => document.body.innerText);
  if (!body1.includes("张敏 · EMP-1001") || !body1.includes("****")) {
    throw new Error("Expected personal watermark and masked phone on candidate list");
  }
  await page.screenshot({ path: path.join(OUT_DIR, "02_candidates_watermark_masked.png"), fullPage: true });

  // 2. Open Candidate Detail Drawer -> screenshot with qualification checks (✓ / !), summary, editable fields
  await page.getByRole("button", { name: "详情与审核" }).first().click();
  await page.waitForSelector("text=资格初筛建议", { timeout: 5000 });
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(OUT_DIR, "03_candidate_detail_drawer.png"), fullPage: true });

  // 3. Open Detokenize Phone modal -> verify disabled submit without reason -> fill reason -> view plaintext once
  await page.getByRole("button", { name: /查看完整手机号/ }).click();
  await page.waitForSelector("text=提交理由并获取", { timeout: 5000 });
  const detokBtn = page.getByRole("button", { name: /提交理由并获取/ });
  if (!(await detokBtn.isDisabled())) {
    throw new Error("Detokenize submit button must be disabled when reason is empty!");
  }
  await page.locator("textarea").first().fill("电话核实骑手到站面试时间与车辆情况");
  await detokBtn.click();
  await page.waitForSelector("text=保险箱审计流水号", { timeout: 5000 });
  await page.waitForTimeout(300);
  await page.screenshot({ path: path.join(OUT_DIR, "04_detokenize_audited_once.png"), fullPage: true });
  await page.getByRole("button", { name: /立即清除关闭/ }).click();
  await page.waitForTimeout(250);

  // 4. Open Reject modal -> verify disabled submit without reason (AC5)
  const rejectTrigger = page.getByRole("button", { name: /标记不合适/ });
  if (await rejectTrigger.isEnabled()) {
    await rejectTrigger.click();
    await page.waitForSelector("text=确认标记不合适", { timeout: 5000 });
    const confirmRej = page.getByRole("button", { name: /确认标记不合适/ });
    if (!(await confirmRej.isDisabled())) {
      throw new Error("Reject confirm button must be disabled when reason is empty!");
    }
    await page.screenshot({ path: path.join(OUT_DIR, "05_reject_reason_required.png"), fullPage: true });
    await page.getByRole("button", { name: "取 消" }).click();
    await page.waitForTimeout(200);
  }

  // Close drawer
  await page.keyboard.press("Escape");
  await page.waitForTimeout(300);

  // 5. Interview Schedule (Day/Week view) + watermark
  await page.getByRole("tab", { name: "面试日程" }).click();
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(OUT_DIR, "06_schedule_week_watermark.png"), fullPage: true });

  // 6. Stations & Quota management + recommend test
  await page.getByRole("tab", { name: "站点与名额管理" }).click();
  await page.waitForTimeout(300);
  await page.getByRole("button", { name: /计算推荐排序/ }).click();
  await page.waitForTimeout(400);
  await page.screenshot({ path: path.join(OUT_DIR, "07_stations_quota_recommend.png"), fullPage: true });

  console.log("Screenshots captured:", fs.readdirSync(OUT_DIR));
  console.log("CONSOLE_ERRORS:", JSON.stringify(consoleErrors));
  console.log("PAGE_ERRORS:", JSON.stringify(pageErrors));
  console.log("BAD_RESPS:", JSON.stringify(badResps));

  await browser.close();
  if (consoleErrors.length || pageErrors.length || badResps.length) {
    process.exit(1);
  }
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
