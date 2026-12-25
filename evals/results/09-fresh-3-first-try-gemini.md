# Eval run: 09-fresh-3-first-try-gemini

2026-12-25T09:25:41+00:00

| Measure | Result |
|---|---|
| Task success | **16/20** (80%) |
| Hard rules broken (diet, allergy, money, consent, address) | **0** |
| Tool calls per task | 7.5 |
| Time per message, median and 95th percentile | 0.52 s, 5.79 s |
| Tokens per task | 5,655 |
| Cost per task at paid prices | $0.00188 |
| Model | gemini-3.5-flash-lite |

| Group | Passed |
|---|---|
| fresh-3 | 16/20 |

### What failed (4)

- `one-less` "2 masala dosas and 2 medu vadas / one dosa less": ordered Masala Dosa: not 2 different dishes
- `anything-cheaper` "chicken biryani / got anything cheaper?": not cheaper: [286, 286]
- `long-story` "hi! so we're having a small get together tonight, 5 of us, everyone likes biryani but one of my friends doesn't eat chicken so maybe mutton? keep it under 2000 please": ordered Hyderabadi Chicken Biryani (Combo), not mutton biryani
- `not-biryani` "not in the mood for biryani, get me something else": ordered Hyderabadi Chicken Biryani (Combo), which has biryani in it
