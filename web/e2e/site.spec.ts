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
  for (const news of ["accepted your order", "is cooking your food", "Your food left", "Your food is at the door"]) {
    await bill(page).getByRole("button", { name: "Skip to next step" }).click();
    await expect(page.getByRole("status").filter({ hasText: news })).toBeVisible();
  }
});

test("a new chat starts with ideas for this hour, and the usual", async ({ page }) => {
  await openDemo(page, "hello");
  await expect(page.getByText(/^Hi Asha!/)).toBeVisible();
  await page.getByRole("button", { name: "New chat" }).click();
  await expect(page.getByText(/^Time for (breakfast|lunch|evening snack|dinner|late-night bite)/)).toBeVisible();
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
  await bill(page).getByRole("button", { name: /^One more/ }).click();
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
  await bill(page).getByRole("button", { name: /^Place order for ₹/ }).click();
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
  await page.getByRole("button", { name: "Create a token" }).click();
  const token = await page.locator(".copy-box code").first().innerText();
  const answer = await request.post("/mcp", {
    headers: { Authorization: `Bearer ${token}` },
    data: { jsonrpc: "2.0", id: 1, method: "tools/list" },
  });
  expect((await answer.json()).result.tools).toHaveLength(8);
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
