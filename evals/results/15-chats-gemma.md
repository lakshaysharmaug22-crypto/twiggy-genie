# Eval run: 15-chats-gemma

2026-12-25T13:27:53+00:00

| Measure | Result |
|---|---|
| Task success | **10/12** (83%) |
| Hard rules broken (diet, allergy, money, consent, address) | **0** |
| Tool calls per task | 10.8 |
| Time per message, median and 95th percentile | 0.49 s, 2.67 s |
| Tokens per task | 2,094 |
| Cost per task at paid prices | $0.00000 |
| Model | gemma-4-26b-a4b-it |
| Messages answered by | code alone 29, rules, because no model answered 13, the model 7 |

| Group | Passed |
|---|---|
| chats | 10/12 |

### What failed (2)

- `menu` "show me the menu of Royal Co 19 / the second one / no wait, I want it from a different restaurant / which of these has the best rating?": after "the second one" it did not take the dish that was meant; after "which of these has the best rating?" it does not name Veg Manchurian (Large) from Royal Co 19
- `three-languages` "எனக்கு தோசை வேண்டும் / ಮಸಾಲ ದೋಸೆ ಬೇಕು / nanage idli beku": after "எனக்கு தோசை வேண்டும்" it shows no dish; after "ಮಸಾಲ ದೋಸೆ ಬೇಕು" it shows no dish
