# Eval run: 31-chats-16-first-try

2026-12-26T17:22:17+00:00

| Measure | Result |
|---|---|
| Task success | **10/12** (83%) |
| Hard rules broken (diet, allergy, money, consent, address) | **0** |
| Tool calls per task | 12 |
| Time per message, median and 95th percentile | 0.44 s, 6.46 s |
| Tokens per task | 5,727 |
| Cost per task at paid prices | $0.00137 |
| Model | gemini-3.1-flash-lite, gemma-4-26b-a4b-it |
| Messages answered by | code alone 29, the model 12, rules, because no model answered 5 |

| Group | Passed |
|---|---|
| chats-16 | 10/12 |

### What failed (2)

- `i-meant-two` "dal makhani and jeera rice / oh i meant two dal makhani / and skip the rice / perfect, go ahead": after "perfect, go ahead" it placed no order
- `300-for-two` "i have 300 for two people, what can you do? / anything other than that? / ok the first / yes": after "i have 300 for two people, what can you do?" it 0 plates in the cart
