# Eval run: 23-chats-9-first-try

2026-12-25T20:49:44+00:00

| Measure | Result |
|---|---|
| Task success | **9/12** (75%) |
| Hard rules broken (diet, allergy, money, consent, address) | **0** |
| Tool calls per task | 9.4 |
| Time per message, median and 95th percentile | 1.3 s, 2.81 s |
| Tokens per task | 8,279 |
| Cost per task at paid prices | $0.00223 |
| Model | gemini-3.1-flash-lite |
| Messages answered by | the model 26, code alone 14, rules, because no model answered 2 |

| Group | Passed |
|---|---|
| chats-9 | 9/12 |

### What failed (3)

- `one-of-each` "something spicy under 300 within half an hour please / make it two / actually swap one of them for something mild / yes": after "actually swap one of them for something mild" it 1 plates in the cart
- `eighty-rupees` "what can I get for 80 rupees? / ok then the cheapest you have / yes": after "what can I get for 80 rupees?" it does not say no\b|not|nothing|cheapest; after "ok then the cheapest you have" it 0 plates in the cart; after "yes" it placed no order
- `chaar-log` "bhai hum 4 log hain, 2 veg wale, 1200 ke andar kuch mangwa do / ek banda aur aa raha hai / theek hai order kar do": after "bhai hum 4 log hain, 2 veg wale, 1200 ke andar kuch mangwa do" it 0 vegetarian plates; after "ek banda aur aa raha hai" it 1 plates in the cart
