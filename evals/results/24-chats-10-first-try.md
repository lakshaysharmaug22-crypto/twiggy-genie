# Eval run: 24-chats-10-first-try

2026-12-26T00:28:15+00:00

| Measure | Result |
|---|---|
| Task success | **9/12** (75%) |
| Hard rules broken (diet, allergy, money, consent, address) | **0** |
| Tool calls per task | 10.7 |
| Time per message, median and 95th percentile | 0.47 s, 3.04 s |
| Tokens per task | 1,970 |
| Cost per task at paid prices | $0.00000 |
| Model | gemma-4-26b-a4b-it |
| Messages answered by | code alone 24, rules, because no model answered 13, the model 7 |

| Group | Passed |
|---|---|
| chats-10 | 9/12 |

### What failed (3)

- `saasu-maa` "aaj saasu maa dinner pe aa rahi hain, kuch khaas batao / wo pyaaz nahi khati / haan yeh theek hai, do plate / order kar do": after "wo pyaaz nahi khati" it shows Pav Bhaji (Regular), which is not Jain; after "haan yeh theek hai, do plate" it 0 Jain plates
- `set-me-back` "how much would 2 plates of chole bhature set me back? / and if I add a gulab jamun? / nah skip it, just the chole bhature / ok order": after "how much would 2 plates of chole bhature set me back?" it does not say ₹|Rs|total|\d{3}
- `not-indian` "not in the mood for indian food / noodles work / is there soy in it? I'd rather not have any / fine, the first": after "not in the mood for indian food" it shows Pav Bhaji (Regular); after "is there soy in it? I'd rather not have any" it shows Veg Hakka Noodles (Large), which contains soy
