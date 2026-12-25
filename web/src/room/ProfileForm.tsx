import { type FormEvent, useEffect, useState } from "react";
import { api, type Diet, type Me, message } from "../api";
import Drawer from "../parts/Drawer";
import FoodRules, { ALLERGENS } from "../parts/FoodRules";

const LABELLED = new Set(ALLERGENS.map(([value]) => value));

export default function ProfileForm({ me, onMe, onClose }: { me: Me; onMe: (me: Me) => void; onClose: () => void }) {
  const { profile } = me;
  const [diet, setDiet] = useState<Diet>(profile.diet);
  const [allergens, setAllergens] = useState(profile.allergens.filter((a) => LABELLED.has(a)));
  const [others, setOthers] = useState(profile.allergens.filter((a) => !LABELLED.has(a)).join(", "));
  const [budget, setBudget] = useState(profile.default_budget?.toString() ?? "");
  const [places, setPlaces] = useState<Record<string, string[]>>({});
  const [city, setCity] = useState(profile.city);
  const [area, setArea] = useState("");
  const [problem, setProblem] = useState("");

  useEffect(() => {
    api.places().then(setPlaces, () => undefined);
  }, []);

  async function save(event: FormEvent) {
    event.preventDefault();
    const extra = others.split(",").map((word) => word.trim()).filter(Boolean);
    const moved = city !== profile.city || area ? { city, ...(area && { area }) } : {};
    try {
      onMe(
        await api.saveProfile({
          diet,
          allergens: [...allergens, ...extra],
          default_budget: budget ? Number(budget) : null,
          ...moved,
        }),
      );
      onClose();
    } catch (error) {
      setProblem(message(error));
    }
  }

  return (
    <Drawer title="Your food rules" onClose={onClose}>
      <form className="form" onSubmit={save}>
        <p className="form-lead">Every search, cart and order follows these, whichever assistant you use.</p>
        <FoodRules diet={diet} allergens={allergens} onDiet={setDiet} onAllergens={setAllergens} />
        <label className="field">
          Other allergies, with commas between them
          <input value={others} onChange={(event) => setOthers(event.target.value)} placeholder="mustard, sesame" />
          <small>Restaurants only label the seven above. For others, Genie reminds you to check with them.</small>
        </label>
        <label className="field">
          Usual budget for one order, in rupees
          <input
            type="number"
            min={50}
            max={100000}
            inputMode="numeric"
            value={budget}
            onChange={(event) => setBudget(event.target.value)}
          />
        </label>
        <div className="field-pair">
          <label className="field">
            City
            <select
              value={city}
              onChange={(event) => {
                setCity(event.target.value);
                setArea("");
              }}
            >
              {(Object.keys(places).length ? Object.keys(places) : [city]).map((name) => (
                <option key={name}>{name}</option>
              ))}
            </select>
          </label>
          <label className="field">
            Area
            <select value={area} onChange={(event) => setArea(event.target.value)}>
              <option value="">{city === profile.city ? profile.address_line.split(",")[0] : "City centre"}</option>
              {(places[city] ?? []).map((name) => (
                <option key={name}>{name}</option>
              ))}
            </select>
          </label>
        </div>
        <p className="form-problem" role="alert">
          {problem}
        </p>
        <button className="primary">Save</button>
      </form>
    </Drawer>
  );
}
