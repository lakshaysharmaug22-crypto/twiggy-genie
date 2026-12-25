# Eval run: 22-chats-8-first-try

2026-12-25T20:16:15+00:00

| Measure | Result |
|---|---|
| Task success | **10/12** (83%) |
| Hard rules broken (diet, allergy, money, consent, address) | **0** |
| Tool calls per task | 10.5 |
| Time per message, median and 95th percentile | 1.37 s, 3.02 s |
| Tokens per task | 11,206 |
| Cost per task at paid prices | $0.00300 |
| Model | gemini-3.1-flash-lite |
| Messages answered by | the model 27, code alone 13 |

| Group | Passed |
|---|---|
| chats-8 | 10/12 |

### What failed (2)

- `how-much` "what's the price of pani puri? / get 3 / hmm that's a lot, one less / ok go": after "get 3" it cart is {'Veg Manchurian (Combo)': 2, 'Veg Hakka Noodles (Large)': 1}; after "hmm that's a lot, one less" it cart is {'Pav Bhaji (Regular)': 2}
- `wrong-one` "pav bhaji and a dabeli / remove the pav bhaji / no wait, I meant remove the dabeli and keep the pav bhaji": after "pav bhaji and a dabeli" it cart is {'Dabeli': 1}
