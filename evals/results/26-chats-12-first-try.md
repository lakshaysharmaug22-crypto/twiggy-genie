# Eval run: 26-chats-12-first-try

2026-12-26T08:19:53+00:00

| Measure | Result |
|---|---|
| Task success | **7/12** (58%) |
| Hard rules broken (diet, allergy, money, consent, address) | **0** |
| Tool calls per task | 13 |
| Time per message, median and 95th percentile | 1.44 s, 3.15 s |
| Tokens per task | 14,788 |
| Cost per task at paid prices | $0.00485 |
| Model | gemini-3.5-flash-lite |
| Messages answered by | the model 31, code alone 17 |

| Group | Passed |
|---|---|
| chats-12 | 7/12 |

### What failed (5)

- `mother-asks` "my mother wants to know if the food is freshly made / ok she'll have pani puri / and a pav bhaji for me / how long will it take? / good, please order": after "good, please order" it placed no order
- `dessert-for-eight` "need dessert for 8 people, nothing with nuts / the chocolate one / what's the damage? / ok done": after "the chocolate one" it cart is {'Chocolate Brownie (Regular)': 1}
- `too-heavy` "kadai paneer and jeera rice / change the rice to dal makhani / actually drop the paneer, too heavy / right, place it": after "change the rice to dal makhani" it cart is {'Kadai Paneer': 1, 'Jeera Rice': 1}; after "change the rice to dal makhani" it looked for 'rice dal makhani' as if it were food; after "actually drop the paneer, too heavy" it cart is {'Jeera Rice': 1}
- `how-many-rupees` "sir i am wanting dosa / how many rupees? / less rupees dosa is there? / ok give this": after "how many rupees?" it does not say \d{3}
- `he-wants-chicken` "dinner for us two, I'm veg, he wants butter chicken / something cheaper for me / great, order": after "dinner for us two, I'm veg, he wants butter chicken" it 0 plates in the cart; after "dinner for us two, I'm veg, he wants butter chicken" it 0 x butter chicken, costs Rs 0; after "something cheaper for me" it 0 plates in the cart; after "something cheaper for me" it 0 x butter chicken, costs Rs 0; after "something cheaper for me" it costs Rs 0, before it was Rs 0; after "great, order" it placed no order
