import { useCallback, useEffect, useState } from "react";
import { api, type Cart, message } from "../api";
import Drawer from "../parts/Drawer";
import { CopyBox } from "./Connect";

const KEY = "twiggy-group";

interface Saved {
  link: string;
  expires_at: string;
}

export interface GroupLink {
  link: string | null;
  open: () => Promise<void>;
  close: () => Promise<void>;
}

/** The server only keeps a hash of the link's code, so this browser remembers the link itself. */
export function useGroupLink(): GroupLink {
  const [saved, setSaved] = useState<Saved | null>(() => JSON.parse(sessionStorage.getItem(KEY) ?? "null"));
  const keep = useCallback((next: Saved | null) => {
    next ? sessionStorage.setItem(KEY, JSON.stringify(next)) : sessionStorage.removeItem(KEY);
    setSaved(next);
  }, []);
  useEffect(() => {
    if (!saved) return;
    const end = setTimeout(() => keep(null), Math.max(0, Date.parse(saved.expires_at) - Date.now()));
    return () => clearTimeout(end);
  }, [saved, keep]);

  const open = useCallback(async () => {
    const { code, expires_at } = await api.openGroup();
    keep({ link: `${location.origin}/g/${code}`, expires_at });
  }, [keep]);
  const close = useCallback(async () => {
    await api.closeGroup();
    keep(null);
  }, [keep]);
  return { link: saved?.link ?? null, open, close };
}

export default function Friends({
  group,
  cart,
  onClose,
}: {
  group: GroupLink;
  cart: Cart | null;
  onClose: () => void;
}) {
  const [problem, setProblem] = useState("");
  const attempt = (work: Promise<void>) => work.catch((error) => setProblem(message(error)));
  const friends = [...new Set(cart?.lines.map((line) => line.added_by).filter(Boolean))];

  return (
    <Drawer title="Order with friends" onClose={onClose}>
      <div className="form">
        {group.link ? (
          <>
            <p className="form-lead">
              Send this link. Friends pick dishes from {cart?.restaurant_name ?? "your restaurant"} on their own phones,
              without an account. Their dishes appear on your bill. Only you can place the order.
            </p>
            <CopyBox text={group.link} />
            <a
              className="primary"
              target="_blank"
              rel="noreferrer"
              href={`https://wa.me/?text=${encodeURIComponent(`I'm ordering from ${cart?.restaurant_name}. Add what you want: ${group.link}`)}`}
            >
              Share on WhatsApp
            </a>
            <p className="form-lead" role="status">
              {friends.length
                ? `${friends.join(", ")} ${friends.length > 1 ? "have" : "has"} added dishes.`
                : "Nobody has added a dish yet."}
            </p>
            <button className="link" onClick={() => attempt(group.close())}>
              Close the group order
            </button>
          </>
        ) : (
          <>
            <p className="form-lead">
              Put one dish in your cart first, so everyone knows the restaurant. Then share a link: friends add their
              own dishes, and your allergies stay out of the whole order.
            </p>
            <button className="primary" disabled={!cart?.lines.length} onClick={() => attempt(group.open())}>
              Create a link
            </button>
          </>
        )}
        <p className="form-problem" role="alert">
          {problem}
        </p>
      </div>
    </Drawer>
  );
}
