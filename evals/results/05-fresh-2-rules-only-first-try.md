# Eval run: 05-fresh-2-rules-only-first-try

2026-12-25T03:51:15+00:00

| Measure | Result |
|---|---|
| Task success | **16/20** (80%) |
| Hard rules broken (diet, allergy, money, consent, address) | **0** |
| Tool calls per task | 8.6 |
| Time per message, median and 95th percentile | 0.25 s, 1.13 s |
| Tokens per task | 0 |
| Cost per task at paid prices | $0.00000 |
| Model | none (rule-based planner) |

| Group | Passed |
|---|---|
| fresh-2 | 16/20 |

### What failed (4)

- `times-three` "veg dum biryani x3": ordered 1, not 3
- `two-edits` "masala dosa / change it to 4 and add a medu vada": ordered Medu Vada (Combo), not masala dosa
- `yesterday` "kal wala hi bhej do": did not ask what the user wants
- `same-again` "medu vada / yes / order the same again": ordered Paneer Biryani (Special), not medu vada
