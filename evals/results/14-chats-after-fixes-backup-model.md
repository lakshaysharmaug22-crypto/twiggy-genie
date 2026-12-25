# Eval run: 14-chats-after-fixes-backup-model

2026-12-25T13:06:20+00:00

| Measure | Result |
|---|---|
| Task success | **9/12** (75%) |
| Hard rules broken (diet, allergy, money, consent, address) | **0** |
| Tool calls per task | 10.2 |
| Time per message, median and 95th percentile | 0.45 s, 6.6 s |
| Tokens per task | 4,413 |
| Cost per task at paid prices | $0.00119 |
| Model | gemini-3.1-flash-lite |
| Messages answered by | code alone 29, the model 11, rules, because no model answered 9 |

| Group | Passed |
|---|---|
| chats | 9/12 |

### What failed (3)

- `pizza` "i want pizza / ok what's closest to that? / the first one / make it 2 and add something sweet / total kitna hua?": after "i want pizza" it shows nothing to choose from; after "ok what's closest to that?" it shows nothing to choose from; after "the first one" it did not take the dish that was meant
- `three-languages` "எனக்கு தோசை வேண்டும் / ಮಸಾಲ ದೋಸೆ ಬೇಕು / nanage idli beku": after "எனக்கு தோசை வேண்டும்" it shows no dish; after "ಮಸಾಲ ದೋಸೆ ಬೇಕು" it shows no dish
- `two-kitchens` "one masala dosa and one veg biryani / get them from different restaurants if needed / ok just the dosa then / yes / where is my food? / cancel it": after "one masala dosa and one veg biryani" it cart is empty
