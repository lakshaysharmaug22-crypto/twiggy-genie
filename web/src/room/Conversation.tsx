import { Microphone, Moped, PaperPlaneRight, SpeakerHigh, SpeakerSlash, Stop } from "@phosphor-icons/react";
import { type FormEvent, useEffect, useRef, useState } from "react";
import type { Me } from "../api";
import type { Chat, Heard, Turn } from "../chat";
import DishCard from "./DishCard";
import Ideas from "./Ideas";
import Rail from "./Rail";
import { speak, useListening } from "./voice";

export default function Conversation({ me, chat }: { me: Me; chat: Chat }) {
  const [text, setText] = useState("");
  const [aloud, setAloud] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  const { turns, busy, waitingFor } = chat;

  async function say(words: string, pick?: string) {
    if (!words.trim() || busy) return;
    setText("");
    const answer = await chat.send(words.trim(), pick);
    if (aloud) speak(answer);
  }

  const voice = useListening((words) => {
    setAloud(true); // someone who talks wants to hear the answer
    chat.send(words).then((answer) => (answer ? speak(answer) : setText(words))); // not sent: keep the words
  });

  const last = turns.findLast((turn) => !turn.update);
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [turns.length, last?.text, last?.steps.length, last?.options, last?.busy]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    say(text);
  };

  return (
    <main className="talk">
      <div className="talk-scroll">
        <div className="talk-column">
          {turns.length > 0 && <h1 className="unseen">Chat with Genie</h1>}
          {!chat.ready && turns.length === 0 && (
            <p className="thinking" role="status">
              Opening your chat
            </p>
          )}
          {chat.ready && turns.length === 0 && <Ideas me={me} onChoose={(name, id) => say(name, id)} />}
          {turns.map((turn, i) =>
            turn.update ? (
              <p className="update" role="status" key={turn.key}>
                <Moped size={18} weight="fill" /> {turn.update}
              </p>
            ) : (
              <TurnView
                key={turn.key}
                turn={turn}
                before={turns[i - 1]}
                latest={turn === last}
                onChoose={(name, id) => say(name, id)}
              />
            ),
          )}
          {!busy && last && <QuickAnswers waitingFor={waitingFor} onSay={say} />}
          <div ref={end} />
        </div>
      </div>

      <form className="say" onSubmit={submit}>
        <textarea
          rows={1}
          value={voice.listening ? voice.words : text}
          readOnly={voice.listening}
          maxLength={1000}
          placeholder={voice.listening ? "Listening. Speak in English or Hinglish" : "What would you like?"}
          aria-label="Message to Genie"
          onChange={(event) => setText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              say(text);
            }
          }}
        />
        {voice.supported && (
          <button
            type="button"
            className={`icon-button ${voice.listening ? "hearing" : ""}`}
            aria-label={voice.listening ? "Stop listening" : "Speak your order"}
            title={voice.listening ? "Stop listening" : "Speak your order"}
            disabled={busy}
            onClick={voice.listening ? voice.stop : voice.start}
          >
            {voice.listening ? <Stop size={20} weight="fill" /> : <Microphone size={20} />}
          </button>
        )}
        <button
          type="button"
          className="icon-button"
          aria-pressed={aloud}
          aria-label="Read answers aloud"
          title="Read answers aloud"
          onClick={() => {
            if (aloud) speechSynthesis.cancel();
            setAloud(!aloud);
          }}
        >
          {aloud ? <SpeakerHigh size={20} /> : <SpeakerSlash size={20} />}
        </button>
        <button className="send" aria-label="Send" disabled={busy || !text.trim()}>
          <PaperPlaneRight size={20} weight="fill" />
        </button>
        {voice.problem && (
          <p className="say-problem" role="alert">
            {voice.problem}
          </p>
        )}
      </form>
    </main>
  );
}

interface TurnProps {
  turn: Turn;
  before?: Turn;
  latest: boolean;
  onChoose: (name: string, id: string) => void;
}

function TurnView({ turn, before, latest, onChoose }: TurnProps) {
  const noted = describe(turn.heard);
  const isNew = noted && noted !== describe(before?.heard);
  return (
    <article className="turn">
      <p className="you">{turn.you}</p>
      {isNew && <p className="noted">Noted: {noted}</p>}
      {turn.steps.length > 0 && <Rail steps={turn.steps} usage={turn.usage} open={latest} />}
      <div className={`genie ${turn.failed ? "genie-failed" : ""}`} aria-live="polite">
        {turn.text || (turn.busy && <span className="thinking">Genie is thinking</span>)}
      </div>
      {turn.options && (
        <div className="dishes">
          {turn.options.map((dish) => (
            <DishCard
              key={dish.dish_id}
              dish={dish}
              place={dish.restaurant_name}
              onChoose={latest && !turn.busy ? () => onChoose(dish.name, dish.dish_id) : undefined}
            />
          ))}
        </div>
      )}
    </article>
  );
}

const ANSWERS: Partial<Record<Chat["waitingFor"], [string, string]>> = {
  yes: ["Yes, place it", "No, not yet"],
  second_yes: ["Yes, I am sure", "No, stop"],
  choice: ["", "None of these"],
};

function QuickAnswers({ waitingFor, onSay }: { waitingFor: Chat["waitingFor"]; onSay: (text: string) => void }) {
  const answers = ANSWERS[waitingFor];
  if (!answers) return null;
  const [agree, decline] = answers;
  return (
    <div className="answers">
      {agree && (
        <button className="primary" onClick={() => onSay("Yes")}>
          {agree}
        </button>
      )}
      <button className="outline" onClick={() => onSay("No")}>
        {decline}
      </button>
    </div>
  );
}

const DIET_WORDS: Record<string, string> = { veg: "vegetarian", jain: "Jain", eggetarian: "eggs are fine" };

function describe(heard?: Heard): string {
  if (!heard) return "";
  return [
    heard.max_total && `under ₹${heard.max_total}`,
    heard.max_price && `under ₹${heard.max_price} each`,
    heard.max_eta && `within ${heard.max_eta} minutes`,
    heard.min_spice && "spicy",
    heard.max_spice !== undefined && "mild",
    heard.min_rating && `rated ${heard.min_rating} or more`,
    heard.diet && DIET_WORDS[heard.diet],
    ...(heard.avoid ?? []).map((food) => `no ${food.replace("_", " ")}`),
  ]
    .filter(Boolean)
    .join(", ");
}
