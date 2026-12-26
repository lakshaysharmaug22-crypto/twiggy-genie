# Eval run: 29-chats-14-first-try

2026-12-26T10:52:46+00:00

| Measure | Result |
|---|---|
| Task success | **10/12** (83%) |
| Hard rules broken (diet, allergy, money, consent, address) | **0** |
| Tool calls per task | 13.8 |
| Time per message, median and 95th percentile | 1.1 s, 3.21 s |
| Tokens per task | 11,301 |
| Cost per task at paid prices | $0.00374 |
| Model | gemini-3.5-flash-lite |
| Messages answered by | the model 25, code alone 24 |

| Group | Passed |
|---|---|
| chats-14 | 10/12 |

### What failed (2)

- `hungover` "so hungover, need something greasy / do you have biryani? / the egg one / yes": after "the egg one" it cart is {'Mutton Biryani': 1, 'Egg Biryani (Large)': 1}
- `one-rice-less` "paneer butter masala and 2 jeera rice / is that too much for two people? / take one rice off / place it / how many minutes now?": after "take one rice off" it cart is {'Paneer Butter Masala (Special)': 1}
