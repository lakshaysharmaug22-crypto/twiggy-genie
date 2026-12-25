import { type FormEvent, useEffect, useState } from "react";
import { api, type Diet, type Me, message } from "../api";
import Drawer from "../parts/Drawer";
import FoodRules from "../parts/FoodRules";

interface Props {
  start: "log in" | "sign up";
  onClose: () => void;
  onEnter: (me: Me) => void;
}

export default function Account({ start, onClose, onEnter }: Props) {
  const [mode, setMode] = useState(start);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [diet, setDiet] = useState<Diet>("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [places, setPlaces] = useState<Record<string, string[]>>({});
  const [city, setCity] = useState("Bengaluru");

  useEffect(() => {
    if (mode === "sign up") api.places().then(setPlaces, () => undefined);
  }, [mode]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = Object.fromEntries(new FormData(event.currentTarget)) as Record<string, string>;
    setBusy(true);
    setProblem("");
    try {
      onEnter(
        mode === "log in"
          ? await api.logIn(form.email, form.password)
          : await api.signUp({
              name: form.name,
              email: form.email,
              password: form.password,
              diet,
              allergens,
              default_budget: form.budget ? Number(form.budget) : null,
              city,
              area: form.area || null,
              street: form.street,
            }),
      );
    } catch (error) {
      setProblem(message(error));
      setBusy(false);
    }
  }

  return (
    <Drawer title={mode === "log in" ? "Log in" : "Sign up"} onClose={onClose}>
      <form className="form" onSubmit={submit}>
        {mode === "sign up" && (
          <label className="field">
            Your name
            <input name="name" required maxLength={60} autoComplete="given-name" />
          </label>
        )}
        <label className="field">
          Email
          <input name="email" type="email" required autoComplete="email" />
        </label>
        <label className="field">
          Password
          <input
            name="password"
            type="password"
            required
            minLength={mode === "sign up" ? 8 : undefined}
            autoComplete={mode === "sign up" ? "new-password" : "current-password"}
          />
          {mode === "sign up" && <small>At least 8 characters</small>}
        </label>
        {mode === "sign up" && (
          <>
            <FoodRules diet={diet} allergens={allergens} onDiet={setDiet} onAllergens={setAllergens} />
            <div className="field-pair">
              <label className="field">
                City
                <select value={city} onChange={(event) => setCity(event.target.value)}>
                  {Object.keys(places).map((name) => (
                    <option key={name}>{name}</option>
                  ))}
                </select>
              </label>
              <label className="field">
                Area
                <select name="area" key={city}>
                  {(places[city] ?? []).map((name) => (
                    <option key={name}>{name}</option>
                  ))}
                </select>
              </label>
            </div>
            <label className="field">
              Flat, building and street
              <input name="street" maxLength={120} autoComplete="street-address" />
            </label>
            <label className="field">
              Usual budget for one order, in rupees
              <input name="budget" type="number" min={50} max={100000} defaultValue={500} inputMode="numeric" />
            </label>
          </>
        )}
        <p className="form-problem" role="alert">
          {problem}
        </p>
        <button className="primary" disabled={busy}>
          {mode === "log in" ? "Log in" : "Sign up"}
        </button>
        <p className="form-switch">
          {mode === "log in" ? "New here?" : "Already have an account?"}{" "}
          <button type="button" className="link" onClick={() => setMode(mode === "log in" ? "sign up" : "log in")}>
            {mode === "log in" ? "Sign up" : "Log in"}
          </button>
        </p>
      </form>
    </Drawer>
  );
}
