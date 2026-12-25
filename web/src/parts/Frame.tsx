import type { ReactNode } from "react";
import { Leaf } from "./marks";

/** A page with one thing to say: a paper bill on a leaf. */
export default function Frame({ children }: { children: ReactNode }) {
  return (
    <div className="frame">
      <Leaf />
      <div className="bill">{children}</div>
    </div>
  );
}
