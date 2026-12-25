import { Minus, Plus } from "@phosphor-icons/react";
import { AnimatePresence, motion } from "motion/react";
import { type Cart, type CartLine, type Preview, rupees } from "../api";
import type { WaitingFor } from "../chat";
import { VegMark } from "../parts/marks";

interface Props {
  cart: Cart | null;
  preview?: Preview;
  waitingFor: WaitingFor;
  busy: boolean;
  onSay: (text: string) => void;
  onQuantity: (line: CartLine, quantity: number) => void;
}

/** The cart as a paper bill. It prints as Genie works, and its buttons say the same things you could type. */
export default function Bill({ cart, preview, waitingFor, busy, onSay, onQuantity }: Props) {
  if (!cart?.lines.length)
    return (
      <section className="bill bill-empty">
        <h2>Your bill</h2>
        <p>Nothing on it yet. Tell Genie what you feel like, and dishes will print here.</p>
      </section>
    );

  const asking = preview && (waitingFor === "yes" || waitingFor === "second_yes");
  const eta = preview?.eta_minutes ?? cart.eta_minutes;
  return (
    <motion.section className="bill" layout initial={{ y: -60, opacity: 0 }} animate={{ y: 0, opacity: 1 }}>
      <h2>{cart.restaurant_name}</h2>
      <BillLines lines={cart.lines} busy={busy} onQuantity={onQuantity} />
      <dl className="bill-sums">
        <div className="bill-total">
          <dt>Total</dt>
          <dd>{rupees(cart.total)}</dd>
        </div>
        {eta && (
          <div>
            <dt>Arrives in</dt>
            <dd>about {eta} minutes</dd>
          </div>
        )}
        {asking && (
          <div>
            <dt>Delivered to</dt>
            <dd>{preview.deliver_to}</dd>
          </div>
        )}
        {cart.over_budget && (
          <div className="bill-over">
            <dt>Above your {rupees(cart.default_budget!)} budget</dt>
            <dd>by {rupees(cart.total - cart.default_budget!)}</dd>
          </div>
        )}
      </dl>
      {asking ? (
        <div className="bill-ask">
          <button className="primary" disabled={busy} onClick={() => onSay("Yes")}>
            {waitingFor === "yes" ? `Place order for ${rupees(cart.total)}` : `Yes, ${rupees(cart.total)} is right`}
          </button>
          <button className="link" disabled={busy} onClick={() => onSay("No")}>
            Not yet
          </button>
        </div>
      ) : (
        <div className="bill-ask">
          <button className="primary" disabled={busy} onClick={() => onSay("Place the order")}>
            Check this bill
          </button>
          <p>Genie checks every rule once more and asks before ordering.</p>
        </div>
      )}
    </motion.section>
  );
}

interface LinesProps {
  lines: CartLine[];
  busy?: boolean;
  onQuantity?: (line: CartLine, quantity: number) => void;
  mine?: string; // on a friend's page, only this person's lines can be changed
  owner?: string;
}

/** Lines grouped by who added them, with what each person owes when there is more than one. */
export function BillLines({ lines, busy, onQuantity, mine, owner = "You" }: LinesProps) {
  const people = [...new Set(lines.map((line) => line.added_by))];
  return (
    <>
      {people.map((person) => {
        const theirs = lines.filter((line) => line.added_by === person);
        return (
          <div className="bill-person" key={person}>
            {people.length > 1 && (
              <h3>
                {person || owner} <span>{rupees(theirs.reduce((sum, line) => sum + line.line_total, 0))}</span>
              </h3>
            )}
            <ul className="bill-lines">
              <AnimatePresence initial={false}>
                {theirs.map((line) => (
                  <motion.li
                    key={line.dish_id}
                    initial={{ height: 0, opacity: 0 }}
                    animate={{ height: "auto", opacity: 1 }}
                    exit={{ height: 0, opacity: 0 }}
                  >
                    <VegMark type={line.veg_type} />
                    <span className="bill-name">{line.name}</span>
                    {onQuantity && (mine === undefined || mine === person) ? (
                      <span className="stepper">
                        <button
                          aria-label={`One less ${line.name}`}
                          disabled={busy}
                          onClick={() => onQuantity(line, line.quantity - 1)}
                        >
                          <Minus size={12} weight="bold" />
                        </button>
                        <output>{line.quantity}</output>
                        <button
                          aria-label={`One more ${line.name}`}
                          disabled={busy}
                          onClick={() => onQuantity(line, line.quantity + 1)}
                        >
                          <Plus size={12} weight="bold" />
                        </button>
                      </span>
                    ) : (
                      <span className="bill-count">{line.quantity}</span>
                    )}
                    <span className="bill-price">{rupees(line.line_total)}</span>
                  </motion.li>
                ))}
              </AnimatePresence>
            </ul>
          </div>
        );
      })}
    </>
  );
}
