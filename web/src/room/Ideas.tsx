import { useEffect, useState } from "react";
import { api, type Me, type Suggestions } from "../api";
import DishCard from "./DishCard";

const WHY: Record<string, string | undefined> = {
  rainy: "Made for this rain",
  hot: "Cool on a hot day",
  cold: "Warm on a cold day",
  "top rated": "Top rated near you",
};

/** Before the first message: what suits the hour and the weather, already checked against this person's rules. */
export default function Ideas({ me, onChoose }: { me: Me; onChoose: (name: string, id: string) => void }) {
  const [now, setNow] = useState<Suggestions>();
  useEffect(() => {
    api.suggestions().then(setNow, () => undefined);
  }, [me]);

  const { usual, weather, meal, ideas } = now ?? {};
  return (
    <section className="ideas">
      <h1>
        {greeting()}, {me.name}.
      </h1>
      {now && (
        <p className="ideas-now">
          Time for {meal}
          {weather && `, and it's ${weather.degrees}° and ${weather.kind} in ${me.profile.city}`}. These fit your diet,
          allergies and budget.
        </p>
      )}
      <div className="dishes">
        {ideas?.map(({ dish, because, restaurant_name }) => (
          <DishCard
            key={dish.dish_id}
            dish={dish}
            place={restaurant_name}
            because={WHY[because]}
            onChoose={() => onChoose(dish.name, dish.dish_id)}
          />
        ))}
      </div>
      {usual?.available && (
        <button className="usual" onClick={() => onChoose(`My usual ${usual.dish}`, usual.dish_id)}>
          Your usual, <strong>{usual.dish}</strong> from {usual.restaurant}? You have ordered it {usual.times} times.
        </button>
      )}
    </section>
  );
}

function greeting(): string {
  const hour = new Date().getHours();
  if (hour < 5) return "Still up";
  if (hour < 12) return "Good morning";
  if (hour < 17) return "Good afternoon";
  return "Good evening";
}
