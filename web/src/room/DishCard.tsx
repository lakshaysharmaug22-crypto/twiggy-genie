import { type Dish, rupees } from "../api";
import { Spice, VegMark } from "../parts/marks";

interface Props {
  dish: Dish;
  place: string;
  because?: string;
  onChoose?: () => void;
}

export default function DishCard({ dish, place, because, onChoose }: Props) {
  return (
    <article className="dish">
      <h3>
        <VegMark type={dish.veg_type} /> {dish.name}
      </h3>
      <p className="dish-place">
        {place}, rated {dish.rating}
      </p>
      <p className="dish-facts">
        <strong>{rupees(dish.price)}</strong>
        <span>{dish.eta_minutes} min</span>
        <Spice level={dish.spice_level} />
      </p>
      {because && <p className="dish-because">{because}</p>}
      {onChoose && (
        <button className="outline" onClick={onChoose}>
          Choose
        </button>
      )}
    </article>
  );
}
