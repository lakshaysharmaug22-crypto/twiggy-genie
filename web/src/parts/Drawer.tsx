import { X } from "@phosphor-icons/react";
import { type ReactNode, useEffect, useRef } from "react";

/** A panel over the page. The browser's own dialog handles focus, Escape and the backdrop. */
export default function Drawer({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => dialog.current?.showModal(), []);
  return (
    <dialog
      ref={dialog}
      className="drawer"
      aria-label={title}
      onClose={onClose}
      onClick={(event) => event.target === dialog.current && dialog.current.close()}
    >
      <div className="drawer-body">
        <header>
          <h2>{title}</h2>
          <button className="icon-button" aria-label="Close" onClick={() => dialog.current?.close()}>
            <X size={20} weight="bold" />
          </button>
        </header>
        {children}
      </div>
    </dialog>
  );
}
