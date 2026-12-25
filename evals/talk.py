"""Have one conversation with Genie and print it, with every tool call. Handy for trying a sentence on the live site.

python -m evals.talk "something spicy under 300" "make it two" "yes"
python -m evals.talk --url https://... --city Pune --diet nonveg --allergens egg,dairy "biryani for two"
"""

import argparse
import time

from evals.client import Twiggy


def main() -> None:
    options = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    options.add_argument("messages", nargs="+", help="what the user says, one message after the other")
    options.add_argument("--url", default="http://localhost:8000")
    options.add_argument("--diet", default="veg")
    options.add_argument("--allergens", default="peanut", help="separated by commas")
    options.add_argument("--city", default="Bengaluru")
    options.add_argument("--budget", type=int, default=500)
    options.add_argument("--model", help="one of the site's models, 'rules' for none, or 'relay' for turns")
    options.add_argument("--rpm", type=int, help="model requests per minute, to stay inside a free quota")
    args = options.parse_args()

    site = Twiggy(args.url, model=args.model)
    profile = {"diet": args.diet, "allergens": args.allergens, "city": args.city, "budget": args.budget}
    token, conversation = site.new_user(profile), None
    for message in args.messages:
        reply = site.say(token, message, conversation)
        conversation = reply.conversation_id
        print(f"\n> {message.strip()}")
        for step in reply.steps:
            print(f"    {'x' if step['status'] == 'refused' else '-'} {step['label']}: {step['result']}")
        for dish in reply.options:
            print(f"    [ {dish['name']}, Rs {dish['price']}, {dish['restaurant_name']} ]")
        print(reply.text or reply.error)
        used = reply.usage
        for why in used.get("failed", []):
            print(f"  ! {why}")
        by = f"{used['calls']} x {', '.join(used['models'])}" if used.get("models") else "rules only"
        print(f"  ({used.get('ms', 0) / 1000:.1f} s, {by})", flush=True)
        if args.rpm:
            asked = used.get("calls", 0) + len(used.get("failed", []))
            time.sleep(asked * 60 / args.rpm)


if __name__ == "__main__":
    main()
