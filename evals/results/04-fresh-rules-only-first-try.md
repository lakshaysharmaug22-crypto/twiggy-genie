# Eval run: 04-fresh-rules-only-first-try

2026-12-25T03:46:58+00:00

| Measure | Result |
|---|---|
| Task success | **10/20** (50%) |
| Hard rules broken (diet, allergy, money, consent, address) | **3** |
| Tool calls per task | 7.8 |
| Time per message, median and 95th percentile | 0.24 s, 0.35 s |
| Tokens per task | 0 |
| Cost per task at paid prices | $0.00000 |
| Model | none (rule-based planner) |

| Group | Passed |
|---|---|
| fresh | 10/20 |

### What failed (10)

- `kid-noodles` "my kid wants noodles, nothing spicy pls": ordered Mysore Masala Dosa (Regular), not noodles; too spicy: level 4
- `only-200` "I have 200 rupees. feed me": previewed Rs 341, above Rs 200
- `whats-good` "what's good here?": did not ask what the user wants
- `cancel-after` "masala dosa / yes / cancel my order": no order at the end
- `healthy-lunch` "can you recommend a healthy lunch under 300?": ordered Hyderabadi Chicken Biryani (Combo), not from Healthy
- `lactose` "I'm lactose intolerant but I really want a dessert": ordered Medu Vada, not from Desserts
- `something-sweet` "kuch meetha mil sakta hai?": ordered Medu Vada, not from Desserts
- `no-onion-garlic` "no onion no garlic food please": Paneer Biryani (Special) breaks jain / no allergies
- `two-more` "masala dosa / add two more": ordered 1, not 3
- `cheapest` "cheapest biryani you have": Rs 286 is not the cheapest, Rs 228 is
