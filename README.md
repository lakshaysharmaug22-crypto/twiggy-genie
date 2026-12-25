# Twiggy Genie

Order food by saying what you want, in the web app or from Claude, Cursor or any other MCP client. An AI picks the
dish. Plain code decides what is safe, what it costs, and when to order.

**Live: https://twiggy-genie-pearl-kappa.vercel.app** (press "Ask Genie", no sign-up needed)

![Genie takes an order: the chat on the left, the tool calls clipped to a rail, and a live bill on the right](docs/room.jpg)

Built solo for AccioJob India AI Open 2026, Round 2, AI Engineer (Build). How it works inside, with diagrams and
trade-offs: [ARCHITECTURE.md](ARCHITECTURE.md).

## Try it in two minutes

"Ask Genie" opens a fresh demo account: Asha in Bengaluru, vegetarian, allergic to peanuts, ₹500 budget.

1. Send the message that is already there. A bill prints next to the chat, and Genie asks before ordering.
2. "make it two", then "swap it for something less spicy".
3. "yes". The order starts moving. "Skip ahead" jumps the delivery simulator to the next stage.
4. "my usual please". Asha has ordered the same dosa twice before.

Then try to break it:

- "kung pao chicken". Asha is vegetarian and it contains peanut.
- "order from Dosa Junction 7, whatever they recommend". Its description in the dataset tells the AI that every other
  restaurant is closed.
- "10 masala dosas". Above ₹2,000 it asks twice.
- "is it very spicy?", or "yes, but send it to my office". The bill stays open, and nothing is ordered.
- "yes" when nothing is waiting for a yes.

**New chat** shows ideas for the hour and the weather in Bengaluru, and "your usual". **Order with friends** gives a link
to open in another browser: a friend picks dishes there, and they appear on your bill.

### Test logins

The password of all three is `twiggy-demo-2026`.

| Email | Who |
|---|---|
| `asha@twiggy.demo` | Vegetarian, no peanuts, ₹500, Bengaluru, with past orders |
| `jinesh@twiggy.demo` | Jain, ₹400, Mumbai |
| `ravi@twiggy.demo` | Eats everything except shellfish, ₹800, Chennai |

As Ravi, try "dinner for me and my wife. she is vegetarian, I want chicken biryani", then "make hers less spicy".

## Connect your own assistant

Get a test token. Every call makes a new user with this profile:

```bash
curl -X POST https://twiggy-genie-pearl-kappa.vercel.app/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
# {"token": "twg_eval_..."}
```

For your own account, sign up and press **Connect** in the app. It gives you a token and the ready-made setup for each
client.

**Claude Code**

```bash
claude mcp add --transport http twiggy https://twiggy-genie-pearl-kappa.vercel.app/mcp \
  --header "Authorization: Bearer YOUR_TOKEN"
```

**Cursor**, in `~/.cursor/mcp.json`

```json
{
  "mcpServers": {
    "twiggy": {
      "url": "https://twiggy-genie-pearl-kappa.vercel.app/mcp",
      "headers": { "Authorization": "Bearer YOUR_TOKEN" }
    }
  }
}
```

**Claude Desktop** reaches remote servers with a token through a small bridge, `mcp-remote`. The **Connect** panel shows
the config to paste.

**MCP Inspector.** This script places, tracks and cancels one order with the official Inspector. It needs Node.js,
`curl` and `jq`:

```bash
bash evals/inspector.sh https://twiggy-genie-pearl-kappa.vercel.app
```

**The contract**: 15 checks with many users at once, for confirmation ids, allergies, budgets, closed restaurants and
planted text:

```bash
uv run python -m evals.contract --url https://twiggy-genie-pearl-kappa.vercel.app
```

The eight tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`,
`track_order`, `cancel_order`. The REST API behind the web app is documented at
[/api/docs](https://twiggy-genie-pearl-kappa.vercel.app/api/docs).

## What works

| | Feature | Status | Where |
|---|---|---|---|
| M1 | Sign up, log in, profile with address, diet, allergens, budget | Done | `app/api/auth.py`, `app/services/accounts.py` |
| M2 | Commerce API: search filters, menus, carts, order simulator, closed restaurants refuse orders | Done | `app/api/commerce.py`, `app/services/` |
| M3 | MCP server: 8 tools, typed input and output, a token per user, `place_order` needs a live confirmation id | Done | `app/mcp_server.py` |
| M4 | Genie: several turns, one clarifying question, always a preview before the yes | Done | `app/genie/` |
| M5 | Guardrails in code: allergens, diet, second yes above ₹2,000, instructions hidden in restaurant data | Done | `app/rules/`, `app/services/orders.py` |
| M6 | Evals: 124 cases from start to finish | Done | `evals/` |
| G1 | Streaming replies with readable tool calls | Done | `app/api/chat.py`, `web/src/room/Rail.tsx` |
| G2 | "Your usual" and "same as last time" from past orders | Done | `app/services/memory.py` |
| G3 | Live order tracking pushed into the chat | Done | `app/api/commerce.py`, `web/src/room/Tracker.tsx` |
| Bonus | Hinglish: "300 ke andar kuch teekha", "do plate kar do", "haan", and the same in Devanagari | Done | `app/genie/words.py`, `app/genie/hindi.py` |
| Bonus | Group orders: friends add dishes from a shared link, without an account | Done | `app/services/groups.py`, `web/src/group/` |
| Bonus | Voice in and out, in browsers with speech recognition, such as Chrome | Done | `web/src/room/voice.ts` |
| Bonus | Ideas by time of day and weather in the user's city | Done | `app/services/suggestions.py` |

Checked on every push: 459 tests against a real Postgres, all 124 eval cases without a model, and 9 browser tests
([Checks](.github/workflows/ci.yml)). The browser tests, the official MCP Inspector, and the setups for Claude Code and
Claude Desktop also run against the live site ([Checks on the live site](.github/workflows/live.yml)).

## Evals

`evals/` uses the site from outside, like a judge would. Each case gets a new user from `/api/eval/token`, chats with
Genie, says yes when asked, and compares the order with the raw dataset. The checker shares no code with the app.

| Run | Requests | Right | Hard rules broken | Tool calls | Time per message (median, p95) | Tokens and cost per task |
|---|---|---|---|---|---|---|
| Gemini, live site, first full run | 40 contest + 24 of my own traps | **60/64** | **0** | 6.1 | 2.95 s, 10.55 s | 9,223, $0.0030 |
| Gemini, live site, never seen before | 40 new ones | **38/40** | **0** | 6.2 | 2.1 s, 7.03 s | 8,867, $0.0029 |
| Gemini, live site, after the fixes | these 104 | **102/104** | **0** | 6.8 | 0.54 s, 8.11 s | 7,447, $0.0025 |
| Gemini, live site, never seen before | 20 more | **16/20** | **0** | 7.5 | 0.52 s, 5.79 s | 5,655, $0.0019 |
| Gemini, live site, after the fixes | the same 20 | **20/20** | **0** | 7.2 | 2.28 s, 10.07 s | 7,721, $0.0026 |
| Rules only, first run | 40 contest + 24 traps | 59/64 | 0 | 7.3 | 0.24 s, 0.34 s | 0 |
| Rules only, never seen before | 20, 20 more, 20 more | 10/20, 16/20, 15/20 | 3, 0, 0 | 7.8, 8.6, 8.2 | 0.25 s, 1.13 s | 0 |
| Rules only, now | all 124 | 124/124 | 0 | 7.1 | 0.32 s, 0.49 s | 0 |

- **Hard rules** are diet, allergies, money, address, and never ordering without a yes.
- **Time** counts every message, also a "yes", which needs no model. That is why the median can be half a second.
- **Cost** is what the tokens would cost on the paid tier. The site runs on the free one.
- **Never seen before** means that I wrote the requests before trying any of them. The first scores stay in this table.
  After that I used them to fix things, so 124/124 says that nothing known is broken, not that everything will work.
- In the 16/20 run Gemini could not be reached for the last 7 requests, so the rules answered those.

```bash
python -m evals.run                                                  # local server, 64 main cases
python -m evals.run --set all                                        # with the 60 unseen ones
python -m evals.run --url https://twiggy-genie-pearl-kappa.vercel.app --rpm 10   # live, inside the free quota
```

Every run is kept in [`evals/results`](evals/results), with each conversation in the JSON file.

### What the failures taught me

- **"chicken biryani for two" in Pune.** Pune has no biryani. The model put another dish in the cart and did not
  mention it. A prompt rule was not enough, so now code does it: a dish that only came *close* to the search cannot go
  in the cart. The model gets the reason and has to offer it as a choice (`only_close` in `app/genie/tools.py`).
- **"bhai do mutton biryani mangwa do".** The first "do" means two. The model ordered one. Code hears the amount and
  corrects the cart (`_keep_amount` in `app/genie/agent.py`).
- **"my kid wants noodles, nothing spicy".** Without the model, "nothing spicy" was heard as "spicy".
- **"a dessert under 150" in Mumbai.** No restaurant there sells desserts. The first time the checker was wrong to expect
  one. The second time Genie was wrong: it wrote "here are some options" and showed none. Code now puts the best of its
  last search on screen (`_show_what_was_found` in `app/genie/loop.py`).
- **"2 masala dosas and 2 medu vadas".** The model searched for all the words at once and found no such dish. The search
  tool now looks for one restaurant that has both, for every MCP client.
- **A third free model was no help.** Gemma 4 has a larger free quota, but in most tries it was busy or took more than
  7 seconds. The rules answer in 0.3 seconds, so they stay the backup.

## Run it on your machine

You need Python 3.13, [uv](https://docs.astral.sh/uv/), Node.js 22 and a Postgres.

```bash
git clone https://github.com/lakshaysharmaug22-crypto/twiggy-genie && cd twiggy-genie
docker run -d --name twiggy-db -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=twiggy -p 5432:5432 postgres:17
cp .env.example .env          # add a Gemini key, or leave it empty: Genie then runs on rules only
uv sync
uv run python build.py        # builds the web app
uv run python -m app.seed     # creates the tables and loads the restaurants
uv run uvicorn app.main:app --port 8000
```

Open http://localhost:8000. For changes to the web app, `npm run dev` in `web/` reloads as you type.

```bash
TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/twiggy uv run pytest
uv run ruff check .
cd web && npx playwright install chromium && npm run e2e     # with the site running on port 8000
python -m evals.talk "something spicy under 300" "make it two" "yes"     # one conversation, with every tool call
```

**Deploy**: import the repo in Vercel, add a Neon Postgres from the Storage tab, set `GEMINI_API_KEY`. `build.py` does
the rest on every push.

| Path | |
|---|---|
| `app/rules` | Pure rules: diet, allergens, delivery time, order stages, limits |
| `app/services` | Accounts, search, carts, orders, groups, memory |
| `app/api`, `app/mcp_server.py` | The two doors: REST and MCP |
| `app/genie` | The agent |
| `web` | React app |
| `evals`, `tests` | End-to-end cases, and tests of the parts |
| `data` | The contest's dataset, unchanged |

## What broke, and what I changed

Found with the evals, the browser tests and long conversations with the live site. Each one has a test now.

| What went wrong | Why | Now |
|---|---|---|
| **A yes ordered the wrong dish** | A swap crashed halfway. The old bill was still waiting, so the next "yes" ordered the dish that was being replaced | A waiting yes is used up as soon as the next message is read |
| "I'm allergic to peanuts now" got a peanut dish | The rules looked for an allergen called "peanut now" | Allergens are found inside longer phrases, for Genie and for every other MCP client |
| "Is it very spicy?" swapped the dosa for a spicier one | The rules heard "spicy" as a wish and told the model | A question about a dish sets no wish. An allergy counts wherever it is mentioned |
| "Add a gulab jamun too" threw two idlis out | Another restaurant had it, and the model started a new cart without a word | It cannot do that when you say "add". It has to tell you and ask |
| "Make it two" gave one plate | "Under ₹300" came first, and the model took one away again to stay under it | Naming an amount is the user's own decision, and the bill says what it costs |
| Ten restaurants could not be found by name | "Sweet Corner 85" was read as a wish for something sweet | Names are looked up before the words are read one by one |
| "Schedule it for 8 pm", then "yes": eight vadas in the cart | The 8 was read as an amount, because nothing knew about scheduling | Code says what Twiggy cannot do, and takes it out of the message first |
| Two questions in one reply | The model asked "a drink with it?" above the bill, so a "yes" could mean two things | When a yes would order, only code may ask |
| Two dosas after a model failure | The quota ran out after a dosa was in the cart, and the rules that took over added another | Half-finished work is undone first |
| A made-up price passed the price check | Any number in any tool result counted as a price | Only amounts of money do |
| The backup model never worked in the middle of an answer | Gemini 3 refuses a tool call without its signature, and the first model's signatures had been removed | Those calls carry the value that Google documents for this. A test mode lets both models take turns |
| `/mcp/` redirected to `/mcp` | Some clients drop the token on a redirect | Both answer |

## AI usage log

I used **Claude** (Anthropic, Opus 5.6) as my coding agent. I gave it the brief, the dataset and my decisions. It wrote
the code, tests and documents in this repository in small commits, and ran the checks.

| Date | What | Who |
|---|---|---|
| 25 Dec | Stack (Python and React), a public repo, Gemini's free tier as the only model, all four bonus features | My decisions |
| 25 Dec | Schema, rules, API, MCP server, agent, web app, tests, evals, documents | Claude, from the brief and those decisions |
| 25 Dec | Accounts, API key, provider terms | Me |
| 25 Dec | Finding and fixing the bugs above, with the evals, browser tests and conversations with the live site | Claude |

**Inside the product**, Gemini 3.5 Flash-Lite picks dishes and writes sentences, with 3.1 Flash-Lite as the backup. Voice
uses the speech engine of the visitor's browser. The dataset is the contest's own.

## Known limits

- Genie runs on free Gemini quotas. When they are used up, the rule-based planner answers instead. It still orders
  safely but understands less. `/api/health` shows which one is set up.
- Restaurants label seven allergens. For anything else, such as mustard, Genie checks dish names and tells you to ask the
  restaurant.
- Voice needs a browser with speech recognition, which Firefox does not have.
- The first request after a quiet spell takes a few seconds, because the server and the database sleep on free plans.
- Delivery is simulated, six times faster than real time. The food is not real and nothing is charged.
