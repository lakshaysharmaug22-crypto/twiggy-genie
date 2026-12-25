// Records docs/clip.gif, the clip at the top of the README, on the real site. Needs ffmpeg.
//   node e2e/clip.mjs https://twiggy-genie-pearl-kappa.vercel.app
import { execFileSync } from "node:child_process";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { chromium } from "@playwright/test";

const site = process.argv[2] ?? "http://localhost:8000";
const out = process.argv[3] ?? "../docs/clip.gif";
const wait = (seconds) => new Promise((done) => setTimeout(done, seconds * 1000));

const browser = await chromium.launch({ executablePath: process.env.CHROME });
const page = await browser.newPage({ viewport: { width: 1180, height: 720 } });

// Chrome sends a picture whenever something on the page has changed.
const frames = [];
const chrome = await page.context().newCDPSession(page);
chrome.on("Page.screencastFrame", ({ data, metadata, sessionId }) => {
  frames.push({ at: metadata.timestamp, png: Buffer.from(data, "base64") });
  chrome.send("Page.screencastFrameAck", { sessionId }).catch(() => undefined);
});

const bill = page.getByRole("complementary", { name: "Your bill" });
async function say(message) {
  await page.getByLabel("Message to Genie").pressSequentially(message, { delay: 45 });
  await wait(0.4);
  await page.getByRole("button", { name: "Send" }).click();
}

await page.goto(site, { waitUntil: "networkidle" });
const ask = page.getByLabel("What would you like to eat?");
await ask.fill("");
await chrome.send("Page.startScreencast", { format: "png" });
await wait(0.6);
await ask.pressSequentially("something spicy under ₹300 in 30 minutes, no peanuts", { delay: 38 });
await wait(0.4);
await page.getByRole("button", { name: "Ask Genie" }).click();
await page.getByRole("button", { name: "Yes, place it" }).waitFor();
await wait(3);
await say("make it two");
await bill.locator("output").filter({ hasText: "2" }).waitFor();
await wait(2);
await say("swap it for something less spicy");
await page.getByRole("button", { name: "Yes, place it" }).waitFor({ state: "hidden" });
await page.getByRole("button", { name: "Yes, place it" }).waitFor();
await wait(3);
await say("yes");
await bill.getByText("You said yes").waitFor();
for (let step = 0; step < 3; step++) {
  await wait(1.2);
  await bill.getByRole("button", { name: "Skip to next step" }).click();
}
await wait(2.5);
await chrome.send("Page.stopScreencast");
await browser.close();

const folder = mkdtempSync(join(tmpdir(), "clip-"));
const list = frames.map(({ at, png }, n) => {
  writeFileSync(join(folder, `${n}.png`), png);
  const shown = n + 1 < frames.length ? frames[n + 1].at - at : 1;
  return `file '${n}.png'\nduration ${shown.toFixed(3)}`;
});
writeFileSync(join(folder, "list.txt"), list.join("\n"));
const filter =
  "fps=12,scale=980:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=128:stats_mode=diff[p];[b][p]paletteuse=dither=none:diff_mode=rectangle";
execFileSync("ffmpeg", ["-y", "-v", "error", "-f", "concat", "-i", join(folder, "list.txt"), "-vf", filter, out]);
console.log(`${frames.length} pictures, ${out}`);
