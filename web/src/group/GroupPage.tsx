import { type FormEvent, useCallback, useEffect, useState } from "react";
import { api, type CartLine, type Diet, type GroupOrder, type Menu, message, Refused, rupees } from "../api";
import FoodRules from "../parts/FoodRules";
import { Leaf, Spice, VegMark, Wordmark } from "../parts/marks";
import { useEvery } from "../parts/useEvery";
import { BillLines } from "../room/Bill";

interface Friend {
  name: string;
  diet: Diet;
  allergens: string[];
}

/** What a friend sees after opening a group link. No account, no address, and no way to place the order. */
export default function GroupPage({ code }: { code: string }) {
  const [group, setGroup] = useState<GroupOrder>();
  const [menu, setMenu] = useState<Menu>();
  const [friend, setFriend] = useState<Friend>();
  const [problem, setProblem] = useState("");
  const [closed, setClosed] = useState("");

  const look = useCallback(
    () =>
      api.group(code).then(setGroup, (error) => {
        if (error instanceof Refused && error.code !== "OFFLINE") setClosed(error.message);
      }),
    [code],
  );

  const over = Boolean(closed) || group?.status === "DELIVERED" || group?.status === "CANCELLED";
  useEffect(() => void look(), [look]);
  useEvery(4000, !over, look);

  const restaurant = group?.restaurant_id;
  const ordered = Boolean(group?.status);
  useEffect(() => {
    if (!friend || !restaurant || ordered) return;
    api.groupMenu(code, friend.diet, friend.allergens).then(setMenu, (error) => setProblem(message(error)));
  }, [code, friend, restaurant, ordered]);

  const change = (dish: Pick<CartLine, "dish_id">, quantity: number) => {
    if (!friend) return;
    setProblem("");
    api
      .groupAdd(code, friend.name, dish.dish_id, quantity, friend.diet, friend.allergens)
      .then(setGroup, (error) => setProblem(message(error)));
  };

  if (closed)
    return (
      <Frame>
        <h1>This group order is over</h1>
        <p>{closed}</p>
        <a className="primary" href="/">
          Order for yourself
        </a>
      </Frame>
    );
  if (!group) return null;

  const mine = (id: string) => group.lines.find((l) => l.dish_id === id && l.added_by === friend?.name)?.quantity ?? 0;
  return (
    <div className="group">
      <main className="group-main">
        <header>
          <Wordmark />
        </header>
        <h1>
          {group.host} is ordering from {group.restaurant_name ?? "a restaurant"}
        </h1>
        {!friend && !ordered && <Hello host={group.host} onReady={setFriend} />}
        {friend && !ordered && menu && (
          <>
            <p className="band-lead">
              Hi {friend.name}. {menu.message} The rest don&rsquo;t fit your rules or {group.host}&rsquo;s.
            </p>
            <ul className="menu">
              {[...menu.dishes]
                .sort((a, b) => Number(b.can_order) - Number(a.can_order) || b.rating - a.rating)
                .map((dish) => (
                  <li key={dish.dish_id} className={dish.can_order ? "" : "menu-no"}>
                    <VegMark type={dish.veg_type} />
                    <span className="menu-name">
                      {dish.name}
                      <small>{dish.can_order ? <Spice level={dish.spice_level} /> : dish.why_not}</small>
                    </span>
                    <strong>{rupees(dish.price)}</strong>
                    {dish.can_order && (
                      <button className="outline" onClick={() => change(dish, mine(dish.dish_id) + 1)}>
                        {mine(dish.dish_id) ? `Add (${mine(dish.dish_id)})` : "Add"}
                      </button>
                    )}
                  </li>
                ))}
            </ul>
          </>
        )}
        {ordered && (
          <p className="band-lead" role="status">
            {group.status === "DELIVERED"
              ? "The food has arrived. Enjoy."
              : group.status === "CANCELLED"
                ? `${group.host} cancelled this order.`
                : `${group.host} placed the order. About ${group.minutes_left} minutes to go.`}
          </p>
        )}
        <p className="form-problem" role="alert">
          {problem}
        </p>
      </main>
      <aside className="side side-open" aria-label="The shared bill">
        <Leaf />
        <div className="side-scroll">
          <section className="bill">
            <h2>{group.restaurant_name ?? "The bill"}</h2>
            <BillLines
              lines={group.lines}
              owner={group.host}
              mine={ordered ? "\u0000" : (friend?.name ?? "\u0000")}
              onQuantity={change}
            />
            <dl className="bill-sums">
              <div className="bill-total">
                <dt>Everyone together</dt>
                <dd>{rupees(group.total)}</dd>
              </div>
            </dl>
            {!ordered && <p className="bill-ask">{group.host} places the order when everyone is ready.</p>}
          </section>
        </div>
      </aside>
    </div>
  );
}

function Hello({ host, onReady }: { host: string; onReady: (friend: Friend) => void }) {
  const [name, setName] = useState("");
  const [diet, setDiet] = useState<Diet>("nonveg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const start = (event: FormEvent) => {
    event.preventDefault();
    const tidy = name.trim().replace(/\s+/g, " ");
    onReady({ name: tidy.replace(/\b\p{L}/gu, (letter) => letter.toUpperCase()), diet, allergens });
  };
  return (
    <form className="form group-hello" onSubmit={start}>
      <p className="form-lead">Tell us who you are, and only dishes you can eat can be added.</p>
      <label className="field">
        Your first name
        <input
          required
          maxLength={20}
          pattern="[\p{L} .'\-]+"
          title="Letters only"
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
        <small>{host} will see it next to your dishes</small>
      </label>
      <FoodRules diet={diet} allergens={allergens} onDiet={setDiet} onAllergens={setAllergens} />
      <button className="primary">Show the menu</button>
    </form>
  );
}

function Frame({ children }: { children: React.ReactNode }) {
  return (
    <div className="frame">
      <Leaf />
      <div className="bill">{children}</div>
    </div>
  );
}
