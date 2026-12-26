# Eval run: 30-chats-15-first-try

2026-12-26T15:32:12+00:00

| Measure | Result |
|---|---|
| Task success | **8/12** (67%) |
| Hard rules broken (diet, allergy, money, consent, address) | **0** |
| Tool calls per task | 11.7 |
| Time per message, median and 95th percentile | 0.57 s, 4.98 s |
| Tokens per task | 7,282 |
| Cost per task at paid prices | $0.00184 |
| Model | gemini-3.1-flash-lite, gemma-4-26b-a4b-it |
| Messages answered by | code alone 24, the model 19, rules, because no model answered 2 |

| Group | Passed |
|---|---|
| chats-15 | 8/12 |

### What failed (4)

- `anniversary` "anniversary dinner tonight, biryani for two, one mutton one chicken / how much for both? / make the mutton one two, my brother is joining / yes": after "how much for both?" it does not name the total, Rs 629; after "make the mutton one two, my brother is joining" it cart is {'Mutton Biryani (Special)': 1, 'Hyderabadi Chicken Biryani (Combo)': 1, 'Hyderabadi Chicken Biryani': 1}
- `jain-parents` "my parents are over and they're jain, lunch for the two of them / any onion or garlic in it? / ok order it": after "my parents are over and they're jain, lunch for the two of them" it shows no dish; after "my parents are over and they're jain, lunch for the two of them" it 0 plates in the cart
- `butter-chicken-after-all` "butter chicken / hmm too heavy, something lighter? / nah, butter chicken it is / yes": after "yes" it placed no order
- `meeting-soon` "got a meeting soon, something south indian that comes in 40 min / make it two, my colleague wants one as well / he's skipping lunch, so only mine / order": after "make it two, my colleague wants one as well" it 3 plates in the cart
