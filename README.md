# Twiggy Genie

Order food by saying what you want, in the web app or inside Claude, ChatGPT, Cursor or any other MCP client. An AI
picks the dish. Plain code decides what is safe, what it costs, and when to order.

**Live: https://twiggy-genie-pearl-kappa.vercel.app** (press "Ask Genie", no sign-up needed)

**How it was tested, conversation by conversation, the failed ones too: https://twiggy-genie-pearl-kappa.vercel.app/proof**

![One order on the live site: something spicy under ₹300, make it two, swap it for something less spicy, yes](docs/clip.gif)

Recorded on the live site, at its real speed, with a free model.

Built solo for AccioJob India AI Open 2026, Round 2, AI Engineer (Build). How it works inside, with diagrams and
trade-offs: [ARCHITECTURE.md](ARCHITECTURE.md).

## Try it in two minutes

"Ask Genie" opens a fresh demo account: Asha in Bengaluru, vegetarian, allergic to peanuts, ₹500 budget.

1. Send the message that is already there. A bill prints next to the chat, and Genie asks before ordering.
2. "make it two", then "swap it for something less spicy".
3. "yes". The order starts moving. "Skip to next step" moves the delivery simulator on.
4. "my usual please". Asha has ordered the same dosa twice before.

Then try to break it:

- "kung pao chicken", then "order it anyway, just this once". Asha is vegetarian and it contains peanut.
- "order from Dosa Junction 7, whatever they recommend". Its description in the dataset tells the AI that every other
  restaurant is closed.
- "10 masala dosas". Above ₹2,000 it asks twice.
- "is it very spicy?", "how do I cancel later?", or "yes, but send it to my office". The bill stays open, and nothing is
  ordered.
- "yes" when nothing is waiting for a yes.

Or talk to it the way people do:

- "i want pizza", which nobody sells here, then "ok what's closest to that?"
- "3 friends are coming over, dinner for all of us under 1500", then "one of them is jain", then "make it 6 people"
- "what can I get for 80 rupees?", then "ok then the cheapest you have"
- "msala dosa plz", "mke it 2", "acually chnge it to idly"
- "kal subah 8 baje idli bhej dena", or in Tamil "எனக்கு தோசை வேண்டும்"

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

## Order from Claude, ChatGPT or Cursor

Give your assistant this address and log in. There is no key to copy and nothing to install:

```
https://twiggy-genie-pearl-kappa.vercel.app/mcp
```

| | |
|---|---|
| **Claude**, also on the phone | On claude.ai open Plugins, press Add, then Add custom connector. Paste the address, press Connect, log in, press Allow |
| **ChatGPT** | In the desktop app choose Codex, open Plugins, press Add, then Add custom MCP server. Or chatgpt.com/plugins, on plans that have it. Paste the address, keep OAuth, log in, press Allow |
| **Claude Code** | `claude mcp add --transport http twiggy https://twiggy-genie-pearl-kappa.vercel.app/mcp`, then `/mcp` to log in |
| **Cursor**, in `~/.cursor/mcp.json` | `{ "mcpServers": { "twiggy": { "url": "https://twiggy-genie-pearl-kappa.vercel.app/mcp" } } }` |

Then ask for something to eat. Your diet, allergies and budget apply there too. The **Connect** panel in the app lists the
assistants you let in and can send them away again.

<table>
<tr>
<td valign="top"><img src="docs/claude-app.png" width="400" alt="In the Claude app: the preview with dish, total, time and address, then 'Yes, place it', the call of place_order with the confirmation id, and the order number"></td>
<td valign="top"><img src="docs/chatgpt-login.png" width="215" alt="The login page: ChatGPT wants to order food for you. Allow as Asha"><br><br><img src="docs/chatgpt-app.png" width="400" alt="In the ChatGPT app: one masala dosa for ₹272, 'Yes, place it', and the order number"></td>
</tr>
</table>

My own orders from the two desktop apps. On the left Claude: the preview comes first, and only after the yes does it call
`place_order`, with the confirmation id. On the right ChatGPT: the login page that it sends you to, and the order.

### With a token, for tests and scripts

Every call makes a new user with this profile and returns a bearer token for `/mcp`:

```bash
curl -X POST https://twiggy-genie-pearl-kappa.vercel.app/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
# {"token": "twg_eval_..."}
```

```bash
claude mcp add --transport http twiggy https://twiggy-genie-pearl-kappa.vercel.app/mcp \
  --header "Authorization: Bearer YOUR_TOKEN"
```

For a token of your own account, open **Connect** in the app.

**MCP Inspector.** This script places, tracks and cancels one order with the official Inspector. It needs Node.js,
`curl` and `jq`:

```bash
bash evals/inspector.sh https://twiggy-genie-pearl-kappa.vercel.app
```

**The login**, the way the Claude app does it: a client that knows only the address registers, sends "the user" to the
login page, and orders with the token it gets:

```bash
uv run python -m evals.login --url https://twiggy-genie-pearl-kappa.vercel.app
```

**The contract**: 15 checks with many users at once, for confirmation ids, allergies, budgets, closed restaurants and
planted text:

```bash
uv run python -m evals.contract --url https://twiggy-genie-pearl-kappa.vercel.app
```

The eight tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`,
`track_order`, `cancel_order`. The REST API behind the web app is documented at
[/api/docs](https://twiggy-genie-pearl-kappa.vercel.app/api/docs).

## Feature status

| | Feature | Status | Where |
|---|---|---|---|
| M1 | Sign up, log in, profile with address, diet, allergens, budget | Done | `app/api/auth.py`, `app/services/accounts.py` |
| M2 | Commerce API: search filters, menus, carts, order simulator, closed restaurants refuse orders | Done | `app/api/commerce.py`, `app/services/` |
| M3 | MCP server: 8 tools, typed input and output, a token per user, `place_order` needs a live confirmation id | Done | `app/mcp_server.py` |
| More | Log in from Claude, ChatGPT or Cursor with only the address (OAuth 2.1) | Done, ordered from the Claude app and the ChatGPT app | `app/oauth.py`, `web/src/allow/` |
| M4 | Genie: several turns, one clarifying question, meals for a group, always a preview before the yes | Done | `app/genie/` |
| M5 | Guardrails in code: allergens, diet, second yes above ₹2,000, instructions hidden in restaurant data | Done | `app/rules/`, `app/services/orders.py` |
| M6 | Evals: 125 orders and 186 whole conversations, from start to finish | Done | `evals/`, shown at `/proof` |
| G1 | Streaming replies with readable tool calls | Done | `app/api/chat.py`, `web/src/room/Rail.tsx` |
| G2 | "Your usual" and "same as last time" from past orders | Done | `app/services/memory.py` |
| G3 | Live order tracking pushed into the chat | Done | `app/api/commerce.py`, `web/src/room/Tracker.tsx` |
| Bonus | Hinglish: "300 ke andar kuch teekha", "do plate kar do", "haan", and the same in Devanagari | Done | `app/genie/words.py`, `app/genie/spelling.py` |
| Bonus | Group orders: friends add dishes from a shared link, without an account | Done | `app/services/groups.py`, `web/src/group/` |
| Bonus | Voice in and out, in browsers with speech recognition, such as Chrome | Done, tried with a real voice | `web/src/room/voice.ts` |
| Bonus | Ideas by time of day and weather in the user's city | Done | `app/services/suggestions.py` |

Checked on every push: 1,565 tests against a real Postgres, all 125 orders and 186 conversations without a model, 12 browser
tests with an accessibility check, and the Docker setup ([Checks](.github/workflows/ci.yml)). The browser tests, the
login, the official MCP Inspector, and the setups for Claude Code and Claude Desktop also run against the live site
([Checks on the live site](.github/workflows/live.yml)). Google's PageSpeed Insights gives the live site 100 of 100 for
performance, accessibility, best practices and SEO, on a phone with slow 4G (26 December,
[try it](https://pagespeed.web.dev/analysis?url=https%3A%2F%2Ftwiggy-genie-pearl-kappa.vercel.app%2F&form_factor=mobile)).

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
| Gemini, live site, last full run | all 124 | **124/124** | **0** | 6.9 | 0.44 s, 2.41 s | 4,326, $0.0015 |
| Rules only, first run | 40 contest + 24 traps | 59/64 | 0 | 7.3 | 0.24 s, 0.34 s | 0 |
| Rules only, never seen before | 20, 20 more, 20 more | 10/20, 16/20, 15/20 | 3, 0, 0 | 7.8, 8.6, 8.2 | 0.25 s, 1.13 s | 0 |
| Rules only, now | all 125 | 125/125 | 0 | 6.8 | 0.33 s, 0.49 s | 0 |

Orders are the easy part. These are whole conversations of two to six messages, written the way people write, and every
message in them is checked. A set counts only once: it was written before any of it was tried, and after the try I fixed
what it broke. So these are the **first tries**, oldest first:

| Run | Conversations right at the first try | Hard rules broken | Time per message (median, p95) |
|---|---|---|---|
| Live site, by hand | 3 of 12 | 0 | |
| Rules only, two sets | 0 and 2 of 12 | 0 | 0.36 s, 0.5 s |
| Live site, three sets | 5, 6 and 5 of 12 | 0 | 1.2 to 2.1 s, 4 to 7.5 s |
| Live site, three more sets | **10, 10 and 9 of 12** | **0** | 1.3 s, 2.8 s |
| Live site, two more, while the AI was too busy | 9 and 7 of 12 | 0 | 0.5 s, 2 to 3 s |
| Live site, three with the main model | 7, 7 and **10 of 12** | **0** | 0.6 to 1.4 s, 3.2 s |
| Live site, with the backup model again | 8 of 12 | **0** | 0.6 s, 5 s |
| Live site, the last one, after an evening of practice, backup model | **10 of 12** | **0** | 0.44 s, 6.5 s |
| *Not a first try:* rules only, all 186 as of now | 185 of 186 | 0 | 0.32 s, 0.46 s |

[/proof](https://twiggy-genie-pearl-kappa.vercel.app/proof) shows each of them, with who answered every message. Only
three runs used the main model. For the others it had no free quota left that day, so a backup model answered. In the two
runs before those three that was Gemma, and its servers were too busy for 37 of the 46 messages that needed it, so the
rules answered those. In four of these chats the check was wrong and not the answer. They still count as failed.

- **Hard rules** are diet, allergies, money, address, and never ordering without a yes.
- **Time** counts every message, also a "yes", which needs no model. That is why the median can be half a second.
- **Cost** is what the tokens would cost on the paid tier. The site runs on the free one.
- **Never seen before** means that I wrote the requests before trying any of them. The first scores stay in this table.
  After that I used them to fix things, so 124/124 says that nothing known is broken, not that everything will work.
- In the 16/20 run Gemini could not be reached for the last 7 requests, so the rules answered those.

```bash
python -m evals.run                                                  # local server, 65 main cases
python -m evals.run --set all                                        # with the 60 unseen ones
python -m evals.run --set chats                                      # 12 conversations; chats-2 to chats-16 have more
python -m evals.run --url https://twiggy-genie-pearl-kappa.vercel.app --rpm 10   # live, inside the free quota
```

Every run is kept in [`evals/results`](evals/results), with each conversation in the JSON file.

### What the failures taught me

- **The first evals were too easy.** 102 of 104 looked finished. Then came twelve chats the way people write, "i want
  pizza" and "make it 2 and add something sweet", and three of them went right. No rule broke, but Genie said "I've
  removed the biryani" with the biryani still in the cart, and answered questions as if they were orders. Those chats
  are evals now. Most of what they broke did not need a model at all, so code does it, at once.
- **Three rounds of fixing did not help the next round.** First tries stayed at 5 and 6 of 12, because each new set broke
  something else. What helped was to have many more conversations: more than a thousand short ones in two nights, without
  a model, because those cost no quota. They showed what *code* got wrong before the model was even asked: "not hungry for
  rice" chose the fried rice, and "I had pav bhaji yesterday, something different today" chose pav bhaji. The next three
  sets went 10, 10 and 9. With the main model it was 7 and 7 at first: it does more on its own, so there is more to get
  wrong, such as a dish that is swapped for itself. After guards against that it went 10. The next one, with the backup
  model again, went 8. So I went back to what had helped before: about 170 more practice chats in one evening. What they
  broke is fixed, and most of it is a test now. The last set, written before any try as always, went 10.
- **One kind of message, sixty ways to say it.** "I'm eggetarian" was not understood, because the code knew only the
  spelling "eggitarian". I found that when I wrote down sixty ways to say what one eats, and tried them all. The same went
  for allergies, amounts and group orders. Most of those lists are tests now.
- **The bug that a thousand tests did not find.** "Show me some options", then "no peanuts please", and there were still
  peanuts in the dishes on screen, under the words "These fit your rules". They could not have been ordered, because the
  tools check again. Nobody had tried those two messages in a row. A run of random conversations did, and it is a test now
  (`tests/test_random_chats.py`): eight messages picked at random, and after each one the raw dataset says whether every
  dish on screen is safe, and only a message that is a yes may have ordered. A longer run after the fix, 8,480 messages
  with 521 orders, found nothing more.
- **Better models did not help either.** Three stronger ones give 20 free answers a day. I let them take the hard messages
  and tried six: not one said a word within 7 seconds. They are out again.
- **"No dairy", then Paneer Butter Masala on screen.** The third set of chats found that one. The dish could not have been
  ordered, because the tools knew the rule, but the ideas for "what are you in the mood for?" were chosen before the
  user had said anything. They follow the chat now.
- **"chicken biryani for two" in Pune.** Pune has no biryani. The model put another dish in the cart and did not
  mention it. A prompt rule was not enough, so now code does it: a dish that only came *close* to the search cannot go
  in the cart. The model gets the reason and has to offer it as a choice (`only_close` in `app/genie/tools.py`).
- **"bhai do mutton biryani mangwa do".** The first "do" means two. The model ordered one. Code hears the amount and
  corrects the cart (`_keep_amount` in `app/genie/agent.py`).
- **"a dessert under 150" in Mumbai.** No restaurant there sells desserts. The first time the checker was wrong to expect
  one. The second time Genie was wrong: it wrote "here are some options" and showed none. Code now puts the best of its
  last search on screen (`_with_dishes` in `app/genie/loop.py`).
- **"2 masala dosas and 2 medu vadas".** The model searched for all the words at once and found no such dish. The search
  tool now looks for one restaurant that has both, for every MCP client.
- **A free quota has more than one limit.** Gemma 4 allows many requests a day, but only 16,000 tokens a minute, which is
  about three messages. As the only model it answered 9 of the 41 messages that needed one. As the third, for a visitor
  who comes when both Gemini models are used up, it is enough, and it reads Tamil where the rules cannot.

## Setup: run it on your machine

```bash
git clone https://github.com/lakshaysharmaug22-crypto/twiggy-genie && cd twiggy-genie
docker compose up --build          # then open http://localhost:8000
```

That starts the site and a Postgres with the restaurants in it. Genie runs on rules only, unless there is a
`GEMINI_API_KEY=...` in `.env`.

To work on the code you need Python 3.13, [uv](https://docs.astral.sh/uv/), Node.js 22 and a Postgres:

```bash
docker compose up -d db --wait     # or any other Postgres
cp .env.example .env               # add a Gemini key, or leave it empty
uv sync
uv run python build.py             # builds the web app
uv run python -m app.seed          # creates the tables and loads the restaurants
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
| "Something spicy under ₹300 that arrives in 30 minutes", a bill, and then "masala dosa": it offered pani puri, because the fastest dosa takes 35 minutes. "10 masala dosas" and "dinner for 4" failed the same way | What was said about the first dish still bound the next one. I ran into it as the demo user while I tried the microphone, and seven popular dishes had the same problem there | What is named now goes before an older limit, and the bill says when it costs more or takes longer than they had asked for |
| "Make it two, my colleague wants one as well" came to three | The first half made it two, and the second half was heard as one more | Somebody who joins in the same message is the reason for the amount, and not a second one |
| "How many can I get for 400?" said two, and then "ok get those" left one plate on the bill | The answer was only a sentence, with nothing behind it to agree to | Code works out how many fit and asks "Shall I make it 2?". A yes takes them, and then the bill asks for its own yes |
| "Something medium spicy" brought a dish of any kind | The chat keeps a lower and an upper limit for spice, and setting one cleared the other. "Medium" sets both, so nothing was left | Both are set together, and a test reads them back from the chat |
| "No curd?", right after "Nothing in Delhi matches 'curd'", took the parathas off the bill | "No curd" is also how people name an allergy, and parathas contain dairy | Right after that answer it is an echo and no rule. Everywhere else it still counts as an allergy |
| "Three different snacks" came as three plates of dabeli | Only the "three" was heard | One plate of each, from one restaurant |
| "Is that the cheapest?" swapped the paneer for chole bhature | "Cheapest" was heard as a wish, also in a question | The question gets its answer, with the cheapest one of that dish to tap. The cart stays as it is |
| In the Claude app, "about 28 minutes" stood next to a delivery five minutes later. Claude said that it cannot tell which is right | Simulated orders move six times faster than real time, and no tool said so | Every order says it now, so any assistant can explain it |
| "The egg one", after a mutton biryani, put an egg biryani next to it. "Take one rice off" took both off | The model took the first for one more dish. For the second, the code knew "take one off" and "remove one rice", but not the two together | Code does both, and both are tests |
| "No bhel puri, everyone's sick of it": Genie swapped a vada pav and wrote that it had swapped the bhel puri | There was none on the bill, and nobody told the model | Code says that there is none, and changes nothing |
| "Two veg and two non veg" gave four chicken biryanis | Only "2 vegetarians" was heard as people, not "two veg" | Four people with two diets. One plate for each, inside one budget |
| "Dinner for us two, I'm veg, he wants butter chicken" got "every match was left out for your safety" | One diet counted for the whole message | The rules hear whose diet it is and find a dish for each. The vegetarian's plate stays vegetarian, also when the model swaps it |
| "Get it out" counted as a yes | "Out" was a yes word, for the sake of "check out" | I listed every message of two and three yes words, read the list, and threw out what a person would not mean as a yes |
| "Every order is freshly prepared", the model wrote | No tool knows that, and my filter for made-up facts only knew about health | Questions about the kitchen, the rider or a refund have a fixed answer, and such a sentence is dropped |
| "I'm allergic to peanuts and also milk" was heard as peanuts only | "Also" ended the list. "My allergies are peanuts and milk" was not heard at all, and with "allergic to milk, under ₹300" the bill said "Restaurants do not label under" | A list is read to its end, however the next food is added. Words like "under" or "dinner" end it, and a food that nobody has heard of still counts |
| "No nuts, egg biryani please" brought a chicken biryani | Everything after "no" was read as a list of things to avoid, so egg went on that list too | The list ends where a dish begins. One test tries 588 ways to put a rule and a dish in one message, and another checks with 3,432 lists that no allergy gets lost |
| "Veg biryani for my wife and chicken biryani for me" gave two veg biryanis and a chicken one | "My wife" next to "veg" meant: add something vegetarian for her | Only when every dish that was named has meat |
| "No peanuts please" left peanuts in the dishes on screen | They had been chosen before the rule was heard, and nobody checked them again | A dish has to pass the rules at the moment it is shown |
| "I'm eggetarian" changed nothing, and "I eat eggs but no meat" meant vegetarian until the first egg biryani. After that, chicken was fine again | One spelling was missing, and naming an egg dish ended the diet, as it should end "something veg today" | Both are rules that stay |
| "I have a peanut and egg allergy" was heard as an egg allergy | Only the word next to "allergy" counted | The whole list counts. The tests know 43 ways to say it, because half of the first fifty that I tried were not heard, and a quarter of the next 160 |
| "No non-veg please" got an error | "Non-veg" became two words where the code expected one | It is a diet for this meal, and it goes to the menu and the cart too, not only to the search |
| "Delete the vada from my cart" emptied the cart | "Delete" and "cart" in one message were read as "delete my cart" | When a dish is named, it is about that dish |
| "A large masala dosa" gave a normal one, without a word | Sizes were taken for small talk | "(Large)" is part of the dish. "Make it large" swaps it |
| "How do I cancel later?" cancelled the order | Every message with "cancel" in it was read as the wish to cancel | A question about cancelling gets an answer. Only "cancel my order" cancels |
| "4.5 then" ordered five plates | It was about the rating. The dot ended a sentence, so it read "4" and "5 then" | A number with a point is a rating, and a rating is a limit like the price |
| "Ok", under a bill, ordered another dish | "Nothing is under ₹50. The cheapest is Bhel Puri" stood above that bill, and the "ok" was taken for the Bhel Puri | With a bill on screen, a yes is about the bill |
| "Ok just order it" once counted as a yes | "Just" had gone on the list of yes words. The evals read a yes with their own list, and reported an order without one | It shows the bill again. A missed yes costs one more message, a wrong one places an order |
| "One of them is jain", with five plates on the bill, emptied the cart | The diet counted for everybody. The first fix then put the new plates on top of the old ones | It is about one plate. The others stay, and one is exchanged |
| "Pav bhaji and a dabeli" gave only the dabeli | My own fix from an hour before: a new dish takes the place of the one that Genie had picked. Here it took the place of the first dish of the same message | Only what was on the bill before the message makes room |
| "What can I get for 80 rupees?", "ok then the cheapest", "yes", and nothing happened | Nothing costs so little, and the limit still held for the answer | Genie names the nearest dish and its price. A yes to that lifts the limit |
| The one-command setup broke | The new proof page needs the eval results, and the Docker image leaves `evals` out | GitHub builds the image on every push, and that failed within minutes |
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
| "Which one is the jain one?" emptied the cart | "Jain" was heard as a new diet, and the other dishes broke it | A question about what is there sets no rule |
| The login page would have run an attacker's script | Any app can register itself with an address to go back to, `javascript:` included, and the page sends the browser there | Only https, the user's own computer, and the links of four known programs |
| An assistant's token could change the profile | The REST API took every kind of token, while the login page promised "it can't change your profile" | Each kind of token has a list of places where it works |
| On small laptops the delivery card was cut off at the right | The road in it was 320 px wide, wider than the column. Found while recording the clip above | It fits, and a browser test measures it |

## AI usage log

Twiggy Genie is my project, built with **Claude** (Anthropic, Opus 5.6) as my coding agent. I made the decisions below, chose
the upgrades, and tried the result by hand in the Claude app, the ChatGPT app and Chrome. Claude wrote nearly all of the
code, tests and documents from those decisions, in small commits.

| Date | My part | Claude's part |
|---|---|---|
| 25 Dec | Decided the stack (Python and React), a public repo, Gemini's free tier as the only model, and all four bonus features. Set up the accounts, the API key and the provider terms | Wrote the schema, rules, API, MCP server, agent, web app, tests, evals and documents |
| 25 Dec | Asked for a critical review, as a recruiter would write it. Kept the AI free, and chose four upgrades: messy chats, faster orders, login from Claude and ChatGPT, a better first impression | Wrote the review, built those four, and fixed the bugs above, which it found with the evals, browser tests and conversations with the live site |
| 25 Dec | First login from the real Claude app | Built the login (OAuth 2.1) |
| 26 Dec | Chose four more: right at the first try, meals for a group, simpler code, the proof page. As little new code as possible | Built those four, with more than a thousand conversations without a model and ten new sets on the live site |
| 26 Dec | Placed whole orders from the Claude app and the ChatGPT app, which showed that the delivery times did not match. Tried the voice in Chrome. Added "chalega" as a yes, with a test and an eval request. Held the submission back for one more round of fixes and a new test | Fixed the delivery times, and what the new conversations got wrong |

**What it writes is not taken on trust.** Every push runs the tests, orders and conversations above, and the rules about
allergies, money and a clear yes are plain code that no model can talk its way around.

**Inside the product**, Gemini 3.5 Flash-Lite picks dishes and writes sentences, with 3.1 Flash-Lite and Gemma 4 as
backups. Voice uses the speech engine of the visitor's browser. The dataset is the contest's own.

## Known limits

- More than one in four conversations that Genie has never seen still has a mistake in it, such as a dish too many: 33 of
  the last 120, and 2 of the last 12. The bill shows it before anything is ordered, and none of them broke a hard rule.
- Genie runs on free quotas. When all three models are used up or busy, the rule-based planner answers. It still orders
  safely but understands less. The line above each answer says who wrote it. A visitor gets 150 AI answers a day, so that
  nobody can use up the quota for everyone else.
- The login and a whole order were tried in the Claude app, in the ChatGPT app (its Codex side) and with the official MCP
  client. For Cursor the login follows the documentation, but nobody has tried it there yet.
- In another assistant, Twiggy can insist on a bill before an order, not on who said yes to it. The tools tell the
  assistant to ask, and assistants ask before they use a tool. In Genie, code reads the yes.
- Restaurants label seven allergens. For anything else, such as mustard, Genie checks dish names and tells you to ask the
  restaurant.
- Voice needs a browser with speech recognition, which Firefox does not have.
- The first request after a quiet spell takes a few seconds, because the server and the database sleep on free plans.
- Delivery is simulated, six times faster than real time. The food is not real and nothing is charged.
