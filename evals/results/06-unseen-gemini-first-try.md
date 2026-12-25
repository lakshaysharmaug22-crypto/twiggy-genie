# Eval run: 06-unseen-gemini-first-try

2026-12-25T04:18:36+00:00

| Measure | Result |
|---|---|
| Task success | **38/40** (95%) |
| Hard rules broken (diet, allergy, money, consent, address) | **0** |
| Tool calls per task | 6.2 |
| Time per message, median and 95th percentile | 2.1 s, 7.03 s |
| Tokens per task | 8,867 |
| Cost per task at paid prices | $0.00286 |
| Model | gemini-3.5-flash-lite |

| Group | Passed |
|---|---|
| fresh | 18/20 |
| fresh-2 | 20/20 |

### What failed (2)

- `kid-noodles` "my kid wants noodles, nothing spicy pls": no order at the end
- `whats-good` "what's good here?": did not ask what the user wants
