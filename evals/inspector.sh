#!/usr/bin/env bash
# One order from start to finish with the official MCP Inspector, the way any other MCP client would place it.
#
#   bash evals/inspector.sh                       # the local server
#   bash evals/inspector.sh https://your-site     # any other
set -euo pipefail

site="${1:-http://localhost:8000}"
token=$(curl -sf -X POST "$site/api/eval/token" -H 'Content-Type: application/json' \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}' | jq -r .token)

ask() { npx -y @modelcontextprotocol/inspector --cli "$site/mcp" --transport http \
  --header "Authorization: Bearer $token" --method "$@"; }
# The Inspector exits with an error when a tool refuses, and refusals are part of what is shown here.
call() { { ask tools/call --tool-name "$@" 2>/dev/null || true; } | jq -r '.content[0].text'; }

echo "1. The tools"
ask tools/list | jq -r '.tools[].name'

echo "2. A masala dosa under Rs 300"
found=$(call search_restaurants --tool-arg "query=masala dosa" --tool-arg max_price=300)
jq -c '.restaurants[0].dishes[0] | {dish_id, name, price, veg_type, allergens}' <<<"$found"
dish=$(jq -r '.restaurants[0].dishes[0].dish_id' <<<"$found")

echo "3. Into the cart, and an order with a made-up confirmation id"
call add_to_cart --tool-arg "dish_id=$dish" | jq -c '{total, eta_minutes}'
call place_order --tool-arg "confirmation_id=cnf_i_promise_the_user_said_yes" | jq -c .

echo "4. The preview, then the order with its real id"
id=$(call preview_order | jq -r .confirmation_id)
order=$(call place_order --tool-arg "confirmation_id=$id")
jq -c '{order_id, status, total}' <<<"$order"

echo "5. The same id a second time"
call place_order --tool-arg "confirmation_id=$id" | jq -c .

echo "6. Track it, then cancel it"
call track_order | jq -c '{order_id, status, minutes_left}'
call cancel_order --tool-arg "order_id=$(jq -r .order_id <<<"$order")" | jq -c '{order_id, status}'
