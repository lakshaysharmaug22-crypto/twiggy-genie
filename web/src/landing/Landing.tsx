import { type FormEvent, useState } from "react";
import { api, type Me, message } from "../api";
import { Leaf, Wordmark } from "../parts/marks";
import { CopyBox } from "../room/Connect";
import Account from "./Account";
import Flow from "./Flow";
import PrintedBill from "./PrintedBill";

const EXAMPLE = "Order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian";

export default function Landing({ onEnter }: { onEnter: (me: Me, message?: string) => void }) {
  const [text, setText] = useState(EXAMPLE);
  const [opening, setOpening] = useState(false);
  const [problem, setProblem] = useState("");
  const [account, setAccount] = useState<"log in" | "sign up">();

  async function tryIt(event: FormEvent) {
    event.preventDefault();
    setOpening(true);
    try {
      onEnter(await api.demo(), text.trim() || undefined);
    } catch (error) {
      setProblem(message(error));
      setOpening(false);
    }
  }

  return (
    <>
      <main>
        <section className="hero">
          <Leaf />
          <PrintedBill />
          <header className="hero-top">
            <Wordmark />
            <nav aria-label="Your account">
              <button className="plain" onClick={() => setAccount("log in")}>
                Log in
              </button>
              <button className="outline" onClick={() => setAccount("sign up")}>
                Sign up
              </button>
            </nav>
          </header>
          <div className="hero-body">
            <h1>Say what you&rsquo;re hungry for.</h1>
            <p className="lead">
              Genie finds a dish that fits your diet, allergies and budget, shows you the bill, and orders only after
              you say yes.
            </p>
            <form className="hero-ask" onSubmit={tryIt}>
              <textarea
                rows={2}
                maxLength={500}
                aria-label="What would you like to eat?"
                value={text}
                onChange={(event) => setText(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey) {
                    event.preventDefault();
                    event.currentTarget.form!.requestSubmit();
                  }
                }}
              />
              <button disabled={opening}>{opening ? "Opening the demo" : "Ask Genie"}</button>
            </form>
            <p className="hero-note" role="status">
              {problem ||
                "Opens a demo account: Asha in Bengaluru, vegetarian, no peanuts, ₹500 budget. The food isn't real and nothing is charged."}
            </p>
          </div>
        </section>

        <section className="band">
          <h2>What happens after you press send</h2>
          <p className="band-lead">
            The AI chooses the food. Plain code decides what is safe, what it costs and when to order. Pick a situation
            and follow the ticket.
          </p>
          <Flow />
        </section>

        <section className="band bring">
          <div>
            <h2>Order from Claude or ChatGPT too</h2>
            <p className="band-lead">
              Twiggy is an MCP server, so other AI assistants can use the same eight tools as Genie, under the same
              rules. Add this address as a connector and log in. There is nothing to install and no key to copy.
            </p>
          </div>
          <CopyBox text={`${location.origin}/mcp`} />
        </section>
      </main>

      <footer className="foot">
        <p>Built by Lakshay Sharma for India AI Open 2026.</p>
        <nav aria-label="About this project">
          <a href="/proof">How it was tested</a>
          <a href="https://github.com/lakshaysharmaug22-crypto/twiggy-genie">Code</a>
          <a href="https://github.com/lakshaysharmaug22-crypto/twiggy-genie/blob/main/ARCHITECTURE.md">
            How it is built
          </a>
          <a href="/api/docs">API reference</a>
        </nav>
      </footer>

      {account && <Account start={account} onClose={() => setAccount(undefined)} onEnter={onEnter} />}
    </>
  );
}
