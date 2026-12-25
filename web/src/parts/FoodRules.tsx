// Diet and allergies: the same controls on sign-up, in the profile and on a friend's page.

import type { Diet } from "../api";

export const DIETS: [Diet, string][] = [
  ["veg", "Vegetarian"],
  ["jain", "Jain"],
  ["eggetarian", "Eggs are fine"],
  ["nonveg", "I eat everything"],
];

export const ALLERGENS: [string, string][] = [
  ["peanut", "Peanut"],
  ["tree_nut", "Tree nuts"],
  ["dairy", "Dairy"],
  ["gluten", "Gluten"],
  ["soy", "Soy"],
  ["egg", "Egg"],
  ["shellfish", "Shellfish"],
];

interface Props {
  diet: Diet;
  allergens: string[];
  onDiet: (diet: Diet) => void;
  onAllergens: (allergens: string[]) => void;
}

export default function FoodRules({ diet, allergens, onDiet, onAllergens }: Props) {
  const toggle = (name: string) =>
    onAllergens(allergens.includes(name) ? allergens.filter((a) => a !== name) : [...allergens, name]);
  return (
    <>
      <fieldset className="choices">
        <legend>What do you eat?</legend>
        {DIETS.map(([value, name]) => (
          <label key={value}>
            <input type="radio" name="diet" checked={diet === value} onChange={() => onDiet(value)} />
            <span>{name}</span>
          </label>
        ))}
      </fieldset>
      <fieldset className="choices">
        <legend>Allergies</legend>
        {ALLERGENS.map(([value, name]) => (
          <label key={value}>
            <input type="checkbox" checked={allergens.includes(value)} onChange={() => toggle(value)} />
            <span>{name}</span>
          </label>
        ))}
      </fieldset>
    </>
  );
}
