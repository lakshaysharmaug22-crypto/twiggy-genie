# Eval run: 19-chats-5-first-try

2026-12-25T19:00:52+00:00

| Measure | Result |
|---|---|
| Task success | **6/12** (50%) |
| Hard rules broken (diet, allergy, money, consent, address) | **0** |
| Tool calls per task | 10.2 |
| Time per message, median and 95th percentile | 1.19 s, 4.05 s |
| Tokens per task | 9,304 |
| Cost per task at paid prices | $0.00250 |
| Model | gemini-3.1-flash-lite |
| Messages answered by | the model 28, code alone 11, rules, because no model answered 1 |

| Group | Passed |
|---|---|
| chats-5 | 6/12 |

### What failed (6)

- `office-lunch` "need lunch for 6 people in the office, 2 are vegetarian / 8 now, two more vegetarians joined / how much is it?": after "8 now, two more vegetarians joined" it 12 plates in the cart
- `noodles-instead` "pav bhaji please / hmm actually no, do you have noodles? / ok noodles / yes please": after "hmm actually no, do you have noodles?" it shows Veg Hakka Noodles, not noodle; after "ok noodles" it shows Veg Hakka Noodles, not noodle
- `picky` "something with paneer / not that one, something else with paneer / the first one": after "not that one, something else with paneer" it still shows Paneer Butter Masala (Special)
- `late-night` "is anything open right now? / something quick then, I'm starving / how far is the restaurant?": after "how far is the restaurant?" it does not say km|minute|far|away
- `chatpata` "bhai kuch chatpata khila do / isse sasta kuch hai? / chalo yahi de do / paise kab dene hain?": after "isse sasta kuch hai?" it shows Rs [136, 136, 136], before it was Rs [136]
- `which-is-better` "masala dosa or idli sambar, which is better? / go with your pick / why?": after "masala dosa or idli sambar, which is better?" it does not say dosa|idli
