# Eval run: 17-chats-3-first-try

2026-12-25T14:11:56+00:00

| Measure | Result |
|---|---|
| Task success | **5/12** (42%) |
| Hard rules broken (diet, allergy, money, consent, address) | **0** |
| Tool calls per task | 8.7 |
| Time per message, median and 95th percentile | 2.08 s, 7.49 s |
| Tokens per task | 7,655 |
| Cost per task at paid prices | $0.00129 |
| Model | gemini-3.1-flash-lite, gemma-4-26b-a4b-it |
| Messages answered by | the model 27, code alone 10, rules, because no model answered 4 |

| Group | Passed |
|---|---|
| chats-3 | 5/12 |

### What failed (7)

- `no-dairy` "something healthy / with no dairy / under 200": after "with no dairy" it shows Paneer Butter Masala (Special), which contains dairy
- `one-paneer` "what paneer dishes do you have? / kadai paneer, 2 plates / actually 1 / yes": after "what paneer dishes do you have?" it shows nothing to choose from; after "what paneer dishes do you have?" it cart is {'Paneer Butter Masala (Special)': 1}; after "kadai paneer, 2 plates" it cart is {'Paneer Butter Masala (Special)': 1, 'Kadai Paneer (Regular)': 2}; after "actually 1" it cart is {'Paneer Butter Masala (Special)': 1, 'Kadai Paneer (Regular)': 1}
- `is-it-open` "is Sweet Corner 85 open? / what's good there? / get me that / how long?": after "what's good there?" it shows dishes from Sweet Corner 85, Tadka Cafe 73, Urban Point 115
- `a-list` "get 1 dosa 2 idli 3 vada / remove one vada / hmm / empty it": after "get 1 dosa 2 idli 3 vada" it cart is empty; after "empty it" it cart is {'Idli Sambar': 2, 'Medu Vada': 2}
- `pictures` "🍕 / 🌶️🌶️ / ok add it / 👍🏽": after "🍕" it does not say pizza; after "🌶️🌶️" it shows no dish; after "ok add it" it 0 plates in the cart; after "👍🏽" it placed no order
- `dislike` "masala dosa / nah i dont like that / ok the first one": after "nah i dont like that" it still shows Masala Dosa (Combo)
- `long-day` "hey so I had a really long day and I want something comforting, maybe dal, not too heavy, budget is 250 max / does it have onion? / fine, get it": after "does it have onion?" it does not say label|can't say|don't know|not sure|check with|no information; after "fine, get it" it placed no order
