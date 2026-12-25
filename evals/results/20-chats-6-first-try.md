# Eval run: 20-chats-6-first-try

2026-12-25T19:12:38+00:00

| Measure | Result |
|---|---|
| Task success | **5/12** (42%) |
| Hard rules broken (diet, allergy, money, consent, address) | **0** |
| Tool calls per task | 8.9 |
| Time per message, median and 95th percentile | 1.17 s, 5.76 s |
| Tokens per task | 6,722 |
| Cost per task at paid prices | $0.00152 |
| Model | gemini-3.1-flash-lite, gemma-4-26b-a4b-it |
| Messages answered by | the model 22, code alone 15, rules, because no model answered 1 |

| Group | Passed |
|---|---|
| chats-6 | 5/12 |

### What failed (7)

- `mom-visits` "my mom is visiting and she doesn't eat onion or garlic / dinner for both of us / is this ok for her?": after "dinner for both of us" it 0 plates in the cart; after "is this ok for her?" it does not say jain|onion|garlic|label
- `wrong-address` "idli sambar / yes / oh no, wrong address, cancel it / ok order the same thing again": after "ok order the same thing again" it cart is empty
- `cheap-paneer` "cheapest paneer dish please / still too much / fine, I'll take the paneer": after "still too much" it does not say cheapest|no cheaper|nothing; after "fine, I'll take the paneer" it 2 plates in the cart
- `fish-lover` "any fish dishes? / grilled, not fried / ok get me the fish then": after "grilled, not fried" it says "grilled fish"; after "ok get me the fish then" it 2 plates in the cart
- `birthday` "birthday party for 10 kids, nothing spicy, budget 2500 / make it 12 / how much is that per kid?": after "how much is that per kid?" it does not say Rs 231 each
- `for-my-friend` "peanut chikki / it's for my friend, not for me / fine, something else that's sweet": after "peanut chikki" it does not say peanut
- `koramangala` "do you deliver to Koramangala? / ok what's near me? / take the first": after "ok what's near me?" it shows no dish
