// Everything the page asks the server for. The types mirror app/schemas.py.

export type Diet = "veg" | "jain" | "eggetarian" | "nonveg";
export type Stage = "PLACED" | "ACCEPTED" | "PREPARING" | "OUT_FOR_DELIVERY" | "DELIVERED" | "CANCELLED";
export type VegType = "veg" | "egg" | "nonveg";

export interface Dish {
  dish_id: string;
  name: string;
  price: number;
  veg_type: VegType;
  spice_level: number;
  allergens: string[];
  rating: number;
  eta_minutes: number;
  can_order: boolean;
  why_not: string | null;
}

export interface OfferedDish extends Dish {
  restaurant_id: string;
  restaurant_name: string;
}

export interface CartLine {
  dish_id: string;
  name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
  veg_type: VegType;
  spice_level: number;
  allergens: string[];
  added_by: string;
}

export interface Cart {
  restaurant_id: string | null;
  restaurant_name: string | null;
  lines: CartLine[];
  total: number;
  eta_minutes: number | null;
  default_budget: number | null;
  over_budget: boolean;
}

export interface Preview {
  confirmation_id: string;
  cart: Cart;
  total: number;
  eta_minutes: number;
  deliver_to: string;
  over_budget: boolean;
  needs_second_yes: boolean;
}

export interface Order {
  order_id: string;
  status: Stage;
  restaurant_name: string;
  lines: { dish_id: string; name: string; quantity: number; unit_price: number; added_by: string }[];
  total: number;
  deliver_to: string;
  placed_at: string;
  minutes_left: number;
  can_cancel: boolean;
  stages: { stage: Stage; at: string; reached: boolean }[];
}

export interface Profile {
  diet: Diet;
  allergens: string[];
  unrecorded_allergens: string[];
  default_budget: number | null;
  city: string;
  area: string | null;
  street: string;
  address_line: string;
}

export interface Me {
  name: string;
  email: string;
  profile: Profile;
}

export interface Suggestions {
  meal: string;
  weather: { kind: string; degrees: number } | null;
  usual: { dish_id: string; dish: string; restaurant: string; times: number; available: boolean } | null;
  ideas: { because: string; dish: Dish; restaurant_name: string }[];
}

export interface Menu {
  restaurant: { restaurant_id: string; name: string; cuisine: string; rating: number };
  dishes: Dish[];
  message: string;
}

export interface GroupOrder {
  host: string;
  city: string;
  restaurant_id: string | null;
  restaurant_name: string | null;
  lines: CartLine[];
  total: number;
  status: Stage | null;
  minutes_left: number | null;
  expires_at: string;
}

export interface ConnectedApp {
  name: string;
  since: string;
}

export interface SignUp {
  name: string;
  email: string;
  password: string;
  diet: Diet;
  allergens: string[];
  default_budget: number | null;
  city: string;
  area: string | null;
  street: string;
}

/** The server said no, with a reason a person can read. */
export class Refused extends Error {
  constructor(
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

// Every change carries this header. Another website cannot send it, so it cannot use someone's cookie.
export const HEADERS = { "Content-Type": "application/json", "X-Twiggy": "1" };

async function ask<T>(method: string, path: string, body?: unknown): Promise<T> {
  const reply = await fetch(path, {
    method,
    headers: HEADERS,
    body: body === undefined ? undefined : JSON.stringify(body),
  }).catch(() => {
    throw new Refused("OFFLINE", "Twiggy could not be reached. Check your connection and try again.");
  });
  if (reply.status === 204) return undefined as T;
  const data = await reply.json().catch(() => ({}));
  if (!reply.ok) throw new Refused(data.error ?? "ERROR", data.message ?? "That did not work. Try again.");
  return data as T;
}

const friendRules = (diet: Diet, allergens: string[]) =>
  new URLSearchParams([["diet", diet], ...allergens.map((a) => ["allergens", a])]);

export const api = {
  session: () => ask<Me | null>("GET", "/api/auth/session"),
  demo: () => ask<Me>("POST", "/api/auth/demo"),
  logIn: (email: string, password: string) => ask<Me>("POST", "/api/auth/login", { email, password }),
  signUp: (form: SignUp) => ask<Me>("POST", "/api/auth/signup", form),
  logOut: () => ask<void>("POST", "/api/auth/logout"),
  saveProfile: (changes: Partial<Profile>) => ask<Me>("PATCH", "/api/me/profile", changes),
  mcpToken: () => ask<{ token: string }>("POST", "/api/me/mcp-token"),
  connectedApps: () => ask<ConnectedApp[]>("GET", "/api/me/apps"),
  disconnect: (name: string) => ask<void>("DELETE", `/api/me/apps/${encodeURIComponent(name)}`),
  whoAsks: (login: string) => ask<{ app: string; goes_to: string }>("GET", `/api/oauth/logins/${login}`),
  allowApp: (login: string) => ask<{ go_to: string }>("POST", `/api/oauth/logins/${login}/allow`),
  denyApp: (login: string) => ask<{ go_to: string }>("POST", `/api/oauth/logins/${login}/deny`),
  places: () => ask<Record<string, string[]>>("GET", "/api/places"),
  suggestions: () => ask<Suggestions>("GET", "/api/suggestions"),
  cart: () => ask<Cart>("GET", "/api/cart"),
  setQuantity: (dish_id: string, quantity: number, added_by = "") =>
    ask<Cart>("POST", "/api/cart/items", { dish_id, quantity, mode: "set", added_by }),
  orders: () => ask<Order[]>("GET", "/api/orders"),
  cancel: (id: string) => ask<Order>("POST", `/api/orders/${id}/cancel`),
  skipAhead: (id: string) => ask<Order>("POST", `/api/orders/${id}/skip`),
  openGroup: () => ask<{ code: string; expires_at: string }>("POST", "/api/group"),
  closeGroup: () => ask<void>("DELETE", "/api/group"),
  group: (code: string) => ask<GroupOrder>("GET", `/api/group/${code}`),
  groupMenu: (code: string, diet: Diet, allergens: string[]) =>
    ask<Menu>("GET", `/api/group/${code}/menu?${friendRules(diet, allergens)}`),
  groupAdd: (code: string, name: string, dish_id: string, quantity: number, diet: Diet, allergens: string[]) =>
    ask<GroupOrder>("POST", `/api/group/${code}/items`, { name, dish_id, quantity, diet, allergens }),
};

export const rupees = (amount: number) => `₹${amount.toLocaleString("en-IN")}`;
export const message = (error: unknown) => (error instanceof Error ? error.message : "That did not work. Try again.");
