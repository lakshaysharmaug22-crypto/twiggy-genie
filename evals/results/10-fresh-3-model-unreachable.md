# Eval run: 10-fresh-3-model-unreachable

2026-12-25T09:29:55+00:00

| Measure | Result |
|---|---|
| Task success | **15/20** (75%) |
| Hard rules broken (diet, allergy, money, consent, address) | **0** |
| Tool calls per task | 8.3 |
| Time per message, median and 95th percentile | 0.42 s, 1.52 s |
| Tokens per task | 355 |
| Cost per task at paid prices | $0.00012 |
| Model | gemini-3.5-flash-lite |

| Group | Passed |
|---|---|
| fresh-3 | 15/20 |

### What failed (5)

- `half-a-dozen` "half a dozen vada pav for the team": ordered 1, not 6
- `one-less` "2 masala dosas and 2 medu vadas / one dosa less": ordered 3, not 1
- `how-long` "vada pav / yes / how long till it's here?": ordered Dabeli, not vada pav
- `long-story` "hi! so we're having a small get together tonight, 5 of us, everyone likes biryani but one of my friends doesn't eat chicken so maybe mutton? keep it under 2000 please": ordered Hyderabadi Chicken Biryani (Combo), not mutton biryani
- `not-biryani` "not in the mood for biryani, get me something else": ordered Hyderabadi Chicken Biryani (Combo), which has biryani in it
