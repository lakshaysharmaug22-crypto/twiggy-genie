import { createHash } from "node:crypto";
import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

// What a visitor does, in a real browser. Only sentences written by code are checked, so these tests hold
// with a model and without one.

const bill = (page: Page) => page.getByRole("complementary", { name: "Your bill" });

async function openDemo(page: Page, message?: string) {
  await page.goto("/");
  if (message) await page.getByLabel("What would you like to eat?").fill(message);
  await page.getByRole("button", { name: "Ask Genie" }).click();
}

async function say(page: Page, message: string) {
  await page.getByLabel("Message to Genie").fill(message);
  await page.getByRole("button", { name: "Send" }).click();
}

let problems: string[];
test.beforeEach(({ page }) => {
  problems = [];
  page.on("pageerror", (error) => problems.push(error.message));
  page.on("console", (line) => line.type() === "error" && problems.push(line.text()));
});
test.afterEach(() => expect(problems, "errors in the browser console").toEqual([]));

test("ask, change, say yes, and follow the delivery", async ({ page }) => {
  await openDemo(page);
  await expect(bill(page).getByRole("button", { name: /^Place order for ₹/ })).toBeVisible();
  await expect(page.getByText(/^Noted: under ₹300, within 30 minutes, spicy, vegetarian, no peanut$/)).toBeVisible();

  await say(page, "make it two");
  await expect(bill(page).locator("output")).toHaveText("2");
  await expect(page.getByText("above the ₹300 you asked for")).toBeVisible();

  await page.getByRole("button", { name: "Yes, place it" }).click();
  await expect(bill(page).getByText("You said yes")).toBeVisible();
  const spare = () =>
    page.evaluate(() => innerWidth - document.querySelector(".tracker")!.getBoundingClientRect().right);
  expect(await spare(), "the delivery card is cut off").toBeGreaterThan(8);
  for (const news of ["accepted your order", "is cooking your food", "Your food left", "Your food is at the door"]) {
    await bill(page).getByRole("button", { name: "Skip to next step" }).click();
    await expect(page.getByRole("status").filter({ hasText: news })).toBeVisible();
  }
});

test("a new chat starts with ideas for this hour, and the usual", async ({ page }) => {
  await openDemo(page, "hello");
  await expect(page.getByText(/^Hi Asha!/)).toBeVisible();
  await page.getByRole("button", { name: "New chat" }).click();
  await expect(page.getByText(/^Time for (breakfast|lunch|an evening snack|dinner|a late-night bite)/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Choose" })).toHaveCount(3);
  await page.getByRole("button", { name: /^Your usual, Masala Dosa/ }).click();
  await expect(bill(page).getByText(/^Masala Dosa/)).toBeVisible();
  await expect(bill(page).getByRole("button", { name: /^Place order for ₹/ })).toBeVisible();
});

test("a dish with the user's allergen is refused, with something else to choose", async ({ page }) => {
  await openDemo(page, "kung pao chicken");
  const choices = page.getByRole("button", { name: "Choose" });
  await expect(choices.first()).toBeVisible();
  await expect(bill(page).getByText("Nothing on it yet")).toBeVisible();
  await choices.first().click();
  await expect(bill(page).getByRole("button", { name: /^Place order for ₹/ })).toBeVisible();
});

test("changing the bill by hand asks for a new check", async ({ page }) => {
  await openDemo(page, "masala dosa");
  await expect(bill(page).getByRole("button", { name: /^Place order for ₹/ })).toBeVisible();
  await bill(page)
    .getByRole("button", { name: /^One more/ })
    .click();
  await bill(page).getByRole("button", { name: "Check this bill" }).click();
  await expect(bill(page).getByRole("button", { name: /^Place order for ₹/ })).toBeVisible();
  await expect(bill(page).locator("output")).toHaveText("2");
});

test("friends add dishes from a shared link, and only the host can order", async ({ page, browser }) => {
  await openDemo(page, "masala dosa");
  await expect(bill(page).getByRole("button", { name: /^Place order for ₹/ })).toBeVisible();
  await page.getByRole("button", { name: "Order with friends" }).click();
  await page.getByRole("button", { name: "Create a link" }).click();
  const link = await page.locator(".copy-box code").innerText();
  await page.keyboard.press("Escape");

  const friend = await (await browser.newContext()).newPage();
  await friend.goto(link);
  await friend.getByLabel("Your first name").fill("Rahul");
  await friend.getByRole("button", { name: "Show the menu" }).click();
  await friend.getByRole("button", { name: "Add", exact: true }).first().click();
  await expect(friend.getByText("Everyone together")).toBeVisible();
  await expect(friend.getByRole("button", { name: /place/i })).toHaveCount(0);

  await expect(bill(page).getByRole("heading", { name: /Rahul/ })).toBeVisible();
  await bill(page).getByRole("button", { name: "Check this bill" }).click();
  await bill(page)
    .getByRole("button", { name: /^Place order for ₹/ })
    .click();
  await expect(bill(page).getByText("You said yes")).toBeVisible();
  await expect(friend.getByText(/Asha placed the order/)).toBeVisible();
});

test("speaking works like typing, and the answer is read aloud", async ({ page }) => {
  // A stand-in for the browser's speech engine, which needs a microphone.
  await page.addInitScript(() => {
    const spoken: string[] = [];
    Object.assign(window, {
      spoken,
      webkitSpeechRecognition: class {
        onresult?: (event: unknown) => void;
        onend?: () => void;
        start() {
          setTimeout(() => {
            this.onresult?.({ results: [[{ transcript: "do masala dosa bhejo" }]] });
            this.onend?.();
          }, 300);
        }
        stop() {}
      },
      SpeechRecognition: undefined,
    });
    speechSynthesis.speak = (words) => void spoken.push(words.text);
  });
  await openDemo(page, "hello");
  await expect(page.getByText(/^Hi Asha!/)).toBeVisible();
  await page.getByRole("button", { name: "Speak your order" }).click();
  await expect(page.getByText("do masala dosa bhejo")).toBeVisible();
  await expect(bill(page).locator("output")).toHaveText("2");
  await expect.poll(() => page.evaluate(() => (window as any).spoken.join(" "))).toContain("order kar doon?");
});

test("sign up, log out, log in, and get a token that works over MCP", async ({ page, request }) => {
  const email = `test-${Date.now()}@example.com`;
  await page.goto("/");
  await page.getByRole("button", { name: "Sign up" }).click();
  await page.getByLabel("Name").fill("Meera Nair");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("a long password");
  await page.getByLabel("Flat, building and street").fill("12, Lake View");
  await page.getByRole("dialog").getByRole("button", { name: "Sign up" }).click();
  await expect(page.getByRole("button", { name: "Log out" })).toBeVisible();
  await page.waitForLoadState("networkidle"); // a request that is still open when they log out gets a 401
  await page.getByRole("button", { name: "Log out" }).click();
  await page.getByRole("button", { name: "Log in" }).click();
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("a long password");
  await page.getByRole("dialog").getByRole("button", { name: "Log in", exact: true }).first().click();

  await page.getByRole("button", { name: "Meera Nair, your profile" }).click();
  await expect(page.getByLabel("Flat, building and street")).toHaveValue("12, Lake View");
  await page.getByRole("dialog").getByRole("button", { name: "Save" }).click();

  await page.getByRole("button", { name: "Connect" }).click();
  await page.getByText("For scripts: a token instead of a login").click();
  await page.getByRole("button", { name: "Create a token" }).click();
  const token = await page.locator("details .copy-box code").innerText();
  const answer = await request.post("/mcp", {
    headers: { Authorization: `Bearer ${token}` },
    data: { jsonrpc: "2.0", id: 1, method: "tools/list" },
  });
  expect((await answer.json()).result.tools).toHaveLength(8);
});

test("let an assistant in with a normal login, and send it away again", async ({ page, request }) => {
  const back = "https://assistant.example/callback";
  const app = { client_name: "Some assistant", redirect_uris: [back], token_endpoint_auth_method: "none" };
  const { client_id } = await (await request.post("/register", { data: app })).json();
  const verifier = "a-secret-that-only-the-assistant-knows-0123456789";
  const ask = new URLSearchParams({
    client_id,
    redirect_uri: back,
    response_type: "code",
    code_challenge: createHash("sha256").update(verifier).digest("base64url"),
    code_challenge_method: "S256",
  });
  await page.route(`${back}**`, (route) => route.fulfill({ body: "back at the assistant" }));

  await page.goto(`/authorize?${ask}`);
  await expect(page.getByText("Your answer goes to assistant.example.")).toBeVisible();
  await page.getByRole("button", { name: "Just try it with a demo account" }).click();
  await page.getByRole("button", { name: "Allow as Asha" }).click();
  await expect(page.getByText("back at the assistant")).toBeVisible();

  const code = new URL(page.url()).searchParams.get("code")!;
  const form = { grant_type: "authorization_code", code, client_id, redirect_uri: back, code_verifier: verifier };
  const { access_token } = await (await request.post("/token", { form })).json();
  const listTools = () =>
    request.post("/mcp", {
      headers: { Authorization: `Bearer ${access_token}` },
      data: { jsonrpc: "2.0", id: 1, method: "tools/list" },
    });
  expect((await (await listTools()).json()).result.tools).toHaveLength(8);

  await page.goto("/");
  await page.getByRole("button", { name: "Connect" }).click();
  await page.getByRole("button", { name: "Disconnect" }).click();
  await expect(page.getByText("Some assistant")).toBeHidden();
  expect((await listTools()).status()).toBe(401);
});

test("every test conversation can be read, the spoiled ones too", async ({ page }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "How it was tested" }).click();
  const ticket = page.getByRole("complementary", { name: "The open ticket" });
  await expect(ticket.getByText("The AI chose, code checked").first()).toBeVisible();
  await page
    .getByRole("button", { name: /^Spoiled: / })
    .last()
    .click();
  await expect(ticket.getByRole("heading", { name: "What was wrong" })).toBeVisible();
});

test("nothing gets in the way of a screen reader or a keyboard", async ({ page }) => {
  const problems = async () => (await new AxeBuilder({ page }).analyze()).violations.map((v) => `${v.id}: ${v.help}`);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Order from Claude or ChatGPT too" })).toBeVisible();
  await expect.poll(problems).toEqual([]); // a dish that is still fading in has little contrast
  await page.getByRole("button", { name: "Ask Genie" }).click();
  await expect(page.getByRole("button", { name: "Yes, place it" })).toBeVisible();
  await expect.poll(problems).toEqual([]);
  await page.getByRole("button", { name: "Connect" }).click();
  await expect(page.getByRole("heading", { name: "Order from another assistant" })).toBeVisible();
  await expect.poll(problems).toEqual([]);
  await page.goto("/proof");
  await expect(page.getByRole("heading", { name: "Judge Genie by its first tries" })).toBeVisible();
  await expect.poll(problems).toEqual([]);
});

for (const width of [320, 390]) {
  test(`nothing is wider than a ${width} px phone`, async ({ page }) => {
    await page.setViewportSize({ width, height: 780 });
    const spare = () => page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    await page.goto("/");
    expect(await spare()).toBe(0);
    await page.getByRole("button", { name: "Ask Genie" }).click();
    await expect(page.getByRole("button", { name: "Yes, place it" })).toBeVisible();
    expect(await spare()).toBe(0);
  });
}
