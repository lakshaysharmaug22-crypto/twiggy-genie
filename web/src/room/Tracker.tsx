import { FastForward, Moped } from "@phosphor-icons/react";
import { motion } from "motion/react";
import { useEffect, useState } from "react";
import { api, message, type Order, rupees, type Stage } from "../api";

export const NAMES: Record<Stage, string> = {
  PLACED: "Order placed",
  ACCEPTED: "Restaurant said yes",
  PREPARING: "Being cooked",
  OUT_FOR_DELIVERY: "On the road",
  DELIVERED: "At your door",
  CANCELLED: "Cancelled",
};

export const isOver = (order: Order) => order.status === "DELIVERED" || order.status === "CANCELLED";

/** The server pushes the order each time its status changes. */
export function useLiveOrder(order: Order | null, onOrder: (order: Order) => void): void {
  const id = order && !isOver(order) ? order.order_id : null;
  useEffect(() => {
    if (!id) return;
    const live = new EventSource(`/api/orders/${id}/events`);
    live.addEventListener("order", (event) => {
      const fresh: Order = JSON.parse(event.data);
      if (isOver(fresh)) live.close(); // otherwise the browser would reconnect for ever
      onOrder(fresh);
    });
    return () => live.close();
  }, [id, onOrder]);
}

/** One line of news for the conversation. */
export function news(order: Order): string {
  const place = order.restaurant_name;
  return {
    PLACED: "",
    ACCEPTED: `${place} accepted your order. About ${order.minutes_left} minutes to go.`,
    PREPARING: `${place} is cooking your food. About ${order.minutes_left} minutes to go.`,
    OUT_FOR_DELIVERY: `Your food left ${place}. About ${order.minutes_left} minutes to go.`,
    DELIVERED: "Your food is at the door. Enjoy your meal.",
    CANCELLED: `Your order from ${place} is cancelled.`,
  }[order.status];
}

interface Props {
  order: Order;
  onOrder: (order: Order) => void;
  onClear: () => void;
}

export default function Tracker({ order, onOrder, onClear }: Props) {
  const [problem, setProblem] = useState("");
  const act = (request: Promise<Order>) => request.then(onOrder, (error) => setProblem(message(error)));
  return (
    <motion.section className="bill tracker" layout initial={{ y: -40, opacity: 0 }} animate={{ y: 0, opacity: 1 }}>
      <motion.p
        className={`stamp ${order.status === "CANCELLED" ? "stamp-off" : ""}`}
        key={order.status === "CANCELLED" ? "off" : "on"}
        initial={{ scale: 2.2, rotate: -20, opacity: 0 }}
        animate={{ scale: 1, rotate: -7, opacity: 1 }}
        transition={{ type: "spring", stiffness: 420, damping: 22, delay: 0.15 }}
      >
        {order.status === "CANCELLED" ? "Cancelled" : "You said yes"}
      </motion.p>
      <h2>{order.restaurant_name}</h2>
      <p className="tracker-id">
        {order.order_id}, {rupees(order.total)}
      </p>
      {order.status !== "CANCELLED" && (
        <>
          <Road stages={order.stages} status={order.status} />
          <p className="tracker-left" role="status">
            {isOver(order)
              ? "Delivered. Enjoy your meal."
              : `${NAMES[order.status]}, about ${order.minutes_left} minutes to go`}
          </p>
          <Stages order={order} />
        </>
      )}
      <div className="tracker-buttons">
        {!isOver(order) && (
          <button className="outline" onClick={() => act(api.skipAhead(order.order_id))}>
            <FastForward size={16} weight="fill" /> Skip to next step
          </button>
        )}
        {order.can_cancel && (
          <button className="link" onClick={() => act(api.cancel(order.order_id))}>
            Cancel order
          </button>
        )}
        {isOver(order) && (
          <button className="link" onClick={onClear}>
            Clear
          </button>
        )}
      </div>
      {problem && <p className="form-problem">{problem}</p>}
      {!isOver(order) && <p className="tracker-note">This is a simulation. It runs six times faster than real life.</p>}
    </motion.section>
  );
}

function Stages({ order }: { order: Order }) {
  return (
    <ol className="stages">
      {order.stages.map(({ stage, at, reached }) => (
        <li key={stage} className={`${reached ? "reached" : ""} ${stage === order.status ? "now" : ""}`}>
          {NAMES[stage]}
          {reached && <time>{new Date(at).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" })}</time>}
        </li>
      ))}
    </ol>
  );
}

const ROAD = "M12 62C49 62 50 18 90 18S141 64 181 58 224 26 244 24";

/** The scooter waits at the restaurant while the food cooks, then moves with the delivery's own clock. */
function Road({ stages, status }: Pick<Order, "stages" | "status">) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (status !== "OUT_FOR_DELIVERY") return;
    const tick = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(tick);
  }, [status]);

  const at = (stage: Stage) => Date.parse(stages.find((s) => s.stage === stage)!.at);
  const driven = (now - at("OUT_FOR_DELIVERY")) / (at("DELIVERED") - at("OUT_FOR_DELIVERY"));
  const way = status === "DELIVERED" ? 1 : status === "OUT_FOR_DELIVERY" ? Math.min(Math.max(driven, 0), 1) : 0;
  return (
    <div className="road" aria-hidden="true">
      <svg viewBox="0 0 256 80">
        <path d={ROAD} className="road-way" />
        <motion.path d={ROAD} className="road-done" initial={false} animate={{ pathLength: way }} />
        <circle cx="12" cy="62" r="5" />
        <circle cx="244" cy="24" r="5" />
      </svg>
      <span className="scooter" style={{ offsetPath: `path("${ROAD}")`, offsetDistance: `${way * 100}%` }}>
        <Moped size={28} weight="fill" />
      </span>
    </div>
  );
}
