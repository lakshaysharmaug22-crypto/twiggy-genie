import { Plug, SignOut, UserCircle, UsersThree } from "@phosphor-icons/react";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, type Cart, type CartLine, type Me, type Order } from "../api";
import { useChat } from "../chat";
import { Leaf, Wordmark } from "../parts/marks";
import Bill from "./Bill";
import Connect from "./Connect";
import Conversation from "./Conversation";
import Friends, { useGroupLink } from "./Friends";
import ProfileForm from "./ProfileForm";
import Tracker, { isOver, news, useLiveOrder } from "./Tracker";

interface Props {
  me: Me;
  first?: string;
  onMe: (me: Me) => void;
  onLogOut: () => void;
}

/** The signed-in screen: the conversation on the left, the bill on its leaf on the right. */
export default function Room({ me, first, onMe, onLogOut }: Props) {
  const [cart, setCart] = useState<Cart | null>(null);
  const [order, setOrder] = useState<Order | null>(null);
  const [edited, setEdited] = useState(false); // the cart was changed on the bill, so the last preview is out of date
  const [panel, setPanel] = useState<"profile" | "connect" | "friends">();
  const [billOpen, setBillOpen] = useState(false); // on a phone the bill is a sheet
  const group = useGroupLink();

  const followCart = useCallback((fresh: Cart) => {
    setCart(fresh);
    setEdited(false);
  }, []);
  const chat = useChat(followCart, setOrder);
  useLiveOrder(order, setOrder);

  useEffect(() => {
    api.cart().then(setCart, () => undefined);
    api.orders().then(
      ([latest]) => latest && !isOver(latest) && setOrder((current) => current ?? latest),
      () => undefined,
    );
  }, []);

  // The server pushes every new stage. It moves the scooter and is written into the conversation too.
  const lastStage = useRef("");
  const { tell } = chat;
  useEffect(() => {
    if (!order) return;
    const stage = `${order.order_id} ${order.status}`;
    const isNews = lastStage.current.startsWith(order.order_id) && lastStage.current !== stage;
    lastStage.current = stage;
    if (isNews) tell(news(order));
  }, [order, tell]);

  const sentFirst = useRef(false);
  useEffect(() => {
    if (!first || !chat.ready || sentFirst.current) return;
    sentFirst.current = true;
    chat.send(first);
  }, [first, chat]);

  // While a group link is open, friends change the cart from their own phones.
  useEffect(() => {
    if (!group.link) return;
    const look = setInterval(() => api.cart().then(setCart, () => undefined), 4000);
    return () => clearInterval(look);
  }, [group.link]);

  const changeQuantity = (line: CartLine, quantity: number) =>
    api.setQuantity(line.dish_id, quantity, line.added_by).then(
      (fresh) => {
        setCart(fresh);
        setEdited(true);
      },
      () => undefined,
    );

  const preview = edited ? undefined : chat.turns.findLast((turn) => turn.preview)?.preview;
  const count = cart?.lines.reduce((sum, line) => sum + line.quantity, 0) ?? 0;

  return (
    <div className="room">
      <header className="room-top">
        <Wordmark />
        <nav>
          <button onClick={() => setPanel("friends")} className={group.link ? "on" : ""}>
            <UsersThree size={20} /> <span>Order with friends</span>
          </button>
          <button onClick={() => setPanel("connect")}>
            <Plug size={20} /> <span>Connect</span>
          </button>
          <button onClick={() => setPanel("profile")}>
            <UserCircle size={20} /> <span>{me.name}</span>
          </button>
          <button onClick={onLogOut} aria-label="Log out" title="Log out">
            <SignOut size={20} />
          </button>
        </nav>
      </header>

      <Conversation me={me} chat={chat} />

      <aside className={`side ${billOpen ? "side-open" : ""}`} aria-label="Your bill">
        <Leaf />
        <button className="side-handle" aria-expanded={billOpen} onClick={() => setBillOpen(!billOpen)}>
          {count ? `Bill: ${count} ${count === 1 ? "dish" : "dishes"}, ₹${cart!.total.toLocaleString("en-IN")}` : ""}
          {!count && (order ? `Order ${order.status.toLowerCase().replaceAll("_", " ")}` : "Your bill")}
        </button>
        <div className="side-scroll">
          {(count > 0 || !order) && (
            <Bill
              cart={cart}
              preview={preview}
              waitingFor={edited ? "nothing" : chat.waitingFor}
              busy={chat.busy}
              onSay={(text) => {
                setBillOpen(false);
                chat.send(text);
              }}
              onQuantity={changeQuantity}
            />
          )}
          {order && <Tracker order={order} onOrder={setOrder} onClear={() => setOrder(null)} />}
        </div>
      </aside>

      {panel === "profile" && <ProfileForm me={me} onMe={onMe} onClose={() => setPanel(undefined)} />}
      {panel === "connect" && <Connect onClose={() => setPanel(undefined)} />}
      {panel === "friends" && <Friends group={group} cart={cart} onClose={() => setPanel(undefined)} />}
    </div>
  );
}
