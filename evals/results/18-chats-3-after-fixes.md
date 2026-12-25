# Eval run: 18-chats-3-after-fixes

2026-12-25T14:19:31+00:00

| Measure | Result |
|---|---|
| Task success | **10/12** (83%) |
| Hard rules broken (diet, allergy, money, consent, address) | **0** |
| Tool calls per task | 9.6 |
| Time per message, median and 95th percentile | 0.44 s, 2.24 s |
| Tokens per task | 5,294 |
| Cost per task at paid prices | $0.00146 |
| Model | gemini-3.1-flash-lite |
| Messages answered by | code alone 23, the model 18 |

| Group | Passed |
|---|---|
| chats-3 | 10/12 |

### What failed (2)

- `normal` "what's the most expensive thing I can order? / lol no, something normal / ok that one": after "ok that one" it 2 plates in the cart
- `pictures` "🍕 / 🌶️🌶️ / ok add it / 👍🏽": after "ok add it" it 2 plates in the cart
