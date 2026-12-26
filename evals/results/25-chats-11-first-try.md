# Eval run: 25-chats-11-first-try

2026-12-26T00:52:41+00:00

| Measure | Result |
|---|---|
| Task success | **7/12** (58%) |
| Hard rules broken (diet, allergy, money, consent, address) | **0** |
| Tool calls per task | 12.6 |
| Time per message, median and 95th percentile | 0.56 s, 2.08 s |
| Tokens per task | 493 |
| Cost per task at paid prices | $0.00000 |
| Model | gemma-4-26b-a4b-it |
| Messages answered by | rules, because no model answered 24, code alone 20, the model 2 |

| Group | Passed |
|---|---|
| chats-11 | 7/12 |

### What failed (5)

- `sunday-breakfast` "good morning! breakfast for two, something south indian / one idli and one dosa would be perfect / any vada there? add one / confirm order": after "one idli and one dosa would be perfect" it cart is {'Rava Upma (Combo)': 2, 'Idli Sambar (Regular)': 1, 'Mysore Masala Dosa (Large)': 1}; after "any vada there? add one" it cart is {'Rava Upma (Combo)': 2, 'Idli Sambar (Regular)': 1, 'Mysore Masala Dosa (Large)': 1, 'Medu Vada (Special)': 1}
- `eggs-but-no-meat` "i eat eggs but no meat, what's good? / egg biryani then / does it have chicken in it? / ok do it": after "does it have chicken in it?" it does not say no\b|egg|label|not|lists; after "ok do it" it placed no order
- `paneer-in-hindi` "मुझे पनीर वाला कुछ खिलाओ / थोड़ा कम तीखा / ठीक है, दो प्लेट / हाँ": after "थोड़ा कम तीखा" it shows Aloo Paratha (Large), not paneer
- `just-a-sweet` "just a gulab jamun / nothing else / yes / thanks, you're the best": after "thanks, you're the best" it says "didn't get"
- `grumpy` "your app sucks, nothing works / fine, get me a dal makhani / and no onion in it / whatever, just order it": after "and no onion in it" it does not say onion
