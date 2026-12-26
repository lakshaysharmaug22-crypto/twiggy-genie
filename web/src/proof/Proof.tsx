// The first try of every new conversation, as tickets on a rail. They are the result files in evals/results, as the
// eval runs wrote them.

import { Check, X } from "@phosphor-icons/react";
import { motion, useReducedMotion } from "motion/react";
import { useRef, useState } from "react";
import { Wordmark } from "../parts/marks";
import "../styles/proof.css";

interface Ticket {
  id: string;
  passed: boolean;
  broken: string[];
  missed: string[];
  talk: { user: string; genie: string; by: string; steps: string[] }[];
}
interface Round {
  summary: { answered_by: Record<string, number>; seconds_median: number; seconds_p95: number };
  cases: Ticket[];
}

const FILES = import.meta.glob<Round>("../../../evals/results/*-chats*-first-try*.json", {
  eager: true,
  import: "default",
});
const ROUNDS = Object.keys(FILES)
  .sort()
  .map((name, n) => ({ ...FILES[name], number: n + 1 }))
  .reverse(); // the newest first
const TICKETS = ROUNDS.flatMap((round) => round.cases);
const START = TICKETS.find((ticket) => ticket.id === "roommate") ?? TICKETS[0];
const REPO = "https://github.com/lakshaysharmaug22-crypto/twiggy-genie";
const WRONG_CHECKS: Record<string, string> = {
  "set-me-back": "This answer was right and the check was not: the total stands in the bill, where it did not look.",
  grumpy: "This answer was right and the check was not: the warning stands under the bill, where it did not look.",
};
const right = (round: Round) => round.cases.filter((ticket) => ticket.passed).length;

/** Whether the AI was there. In some rounds its free servers were too busy, and code had to answer most of it alone. */
function helper({ summary: { answered_by: by } }: Round): string {
  const [model, instead] = [by["the model"] ?? 0, by["rules, because no model answered"] ?? 0];
  return !model ? "code alone" : instead > model ? "AI too busy" : "with AI";
}

/** `after "get 3" it cart is {'Pani Puri': 2}`, as the check wrote it, in words. */
function readable(problem: string): string {
  const words = problem
    .replace(/ it cart is (\{.*\}|empty)/, " the cart held $1")
    .replace(/'([^']+)': (\d+)/g, "$2 x $1")
    .replace(/[{}]/g, "")
    .replace(/held empty/, "was empty");
  return words[0].toUpperCase() + words.slice(1);
}

export default function Proof() {
  const [open, setOpen] = useState(START);
  const paper = useRef<HTMLElement>(null);
  const broken = TICKETS.reduce((sum, ticket) => sum + ticket.broken.length, 0);
  const { seconds_median: half, seconds_p95: most } = ROUNDS.find((round) => helper(round) === "with AI")!.summary;

  const show = (ticket: Ticket) => {
    setOpen(ticket);
    if (paper.current!.getBoundingClientRect().top > innerHeight * 0.75) paper.current!.scrollIntoView();
  };

  return (
    <div className="proof">
      <header>
        <a href="/" aria-label="Twiggy Genie, start page">
          <Wordmark />
        </a>
        <a className="primary" href="/">
          Ask Genie
        </a>
      </header>
      <main>
        <section>
          <h1>Judge Genie by its first tries</h1>
          <p className="band-lead">
            Twelve new conversations were written for each round, and then tried before any code was changed for them.
            Every ticket is one conversation. Open any of them, the spoiled ones too.
          </p>
          <ol className="rounds">
            {ROUNDS.map((round) => (
              <li key={round.number}>
                <h2>
                  Round {round.number} <small>{helper(round)}</small>
                </h2>
                <div className="hung">
                  {round.cases.map((ticket) => (
                    <button
                      key={ticket.id}
                      className={ticket.passed ? "right" : "spoiled"}
                      aria-pressed={ticket === open}
                      aria-label={`${ticket.passed ? "Right" : "Spoiled"}: ${ticket.talk[0].user}`}
                      onClick={() => show(ticket)}
                    >
                      {ticket.passed ? <Check weight="bold" /> : <X weight="bold" />}
                    </button>
                  ))}
                </div>
                <p>
                  <strong>{right(round)}</strong> of {round.cases.length}
                </p>
              </li>
            ))}
          </ol>
          <p>
            {broken ? `${broken} times a rule` : "No rule"} on diet, allergies, money or asking first was broken in
            these {TICKETS.length} conversations. With the AI at work, half of the answers came within {half.toFixed(1)}{" "}
            seconds, and 95 of 100 within {most.toFixed(1)}.
          </p>
          <p>
            Every spoiled ticket was fixed at its cause. All of them run again on every push, without the AI.{" "}
            <a className="link" href={`${REPO}/tree/main/evals`}>
              How the checks work
            </a>
          </p>
        </section>
        <aside ref={paper} aria-label="The open ticket">
          <Conversation key={open.id} ticket={open} />
        </aside>
      </main>
    </div>
  );
}

/** Plays the conversation again: who worked on each message, and what they did. */
function Conversation({ ticket }: { ticket: Ticket }) {
  const still = useReducedMotion();
  let step = 0;
  const next = () => ({
    initial: { opacity: 0, x: still ? 0 : -8 },
    animate: { opacity: 1, x: 0 },
    transition: { delay: still ? 0 : step++ * 0.13, duration: 0.2 },
  });

  return (
    <div className="bill" tabIndex={0}>
      <p className={`stamp ${ticket.passed ? "" : "stamp-off"}`}>{ticket.passed ? "Right" : "Spoiled"}</p>
      <ol className="talked">
        {ticket.talk.map((message, n) => (
          <li key={n}>
            <motion.p className="they-said" {...next()}>
              “{message.user}”
            </motion.p>
            <motion.p className={message.by === "the model" ? "by-ai" : "by-code"} {...next()}>
              {message.by === "the model" ? "The AI chose, code checked" : "Code alone"}
            </motion.p>
            <ul>
              {message.steps.map((done, i) => (
                <motion.li key={i} {...next()}>
                  {done}
                </motion.li>
              ))}
            </ul>
            <motion.p {...next()}>{message.genie}</motion.p>
          </li>
        ))}
      </ol>
      {ticket.missed.length > 0 && (
        <div className="what-was-wrong">
          <h3>What was wrong</h3>
          {ticket.missed.map((problem) => (
            <p key={problem}>{readable(problem)}</p>
          ))}
          {WRONG_CHECKS[ticket.id] && <p>{WRONG_CHECKS[ticket.id]}</p>}
        </div>
      )}
    </div>
  );
}
