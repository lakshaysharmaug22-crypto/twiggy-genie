# Eval run: 28-chats-13-first-try

2026-12-26T09:48:01+00:00

| Measure | Result |
|---|---|
| Task success | **7/12** (58%) |
| Hard rules broken (diet, allergy, money, consent, address) | **0** |
| Tool calls per task | 12.8 |
| Time per message, median and 95th percentile | 0.64 s, 3.2 s |
| Tokens per task | 12,747 |
| Cost per task at paid prices | $0.00420 |
| Model | gemini-3.5-flash-lite |
| Messages answered by | code alone 26, the model 23 |

| Group | Passed |
|---|---|
| chats-13 | 7/12 |

### What failed (5)

- `exam-night` "studying late and starving, what's under 150? / hmm which one is the least spicy? / ok that one / yes": after "studying late and starving, what's under 150?" it shows no dish
- `grandparents` "my grandparents are over so nothing spicy please, lunch for 4 / grandma doesn't eat onion / that's ok, send it": after "grandma doesn't eat onion" it does not say that nobody labels onion
- `biryani-and-raita` "2 chicken biryani and 1 raita / make that 3 biryanis / no no, 2 was right / yes": after "no no, 2 was right" it 1 x chicken biryani, costs Rs 286
- `roti-nahi` "bhai do butter chicken aur chaar roti / roti nahi hai? toh ek jeera rice / total kitna hua? / chalo mangwa do": after "roti nahi hai? toh ek jeera rice" it cart is {'Jeera Rice': 2, 'Butter Chicken (Special)': 1}
- `which-biryani` "what's better, veg biryani or paneer biryani? / the cheaper one / is it big enough for two? / ok two then / yes": after "is it big enough for two?" it the cart changed: ['Paneer Biryani (Regular)']
