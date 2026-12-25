// The conversation: reads the event stream of one reply and keeps the list of turns.

import { useCallback, useEffect, useRef, useState } from "react";
import { HEADERS, type Cart, type OfferedDish, type Order, type Preview } from "./api";

export interface Step {
  id: number;
  tool: string;
  label: string;
  arguments: Record<string, unknown>;
  status: "running" | "done" | "refused";
  result?: string;
  ms?: number;
}

export interface Heard {
  max_total?: number;
  max_price?: number;
  max_eta?: number;
  min_spice?: number;
  max_spice?: number;
  min_rating?: number;
  diet?: string;
  avoid?: string[];
}

export type WaitingFor = "nothing" | "answer" | "choice" | "yes" | "second_yes";

export interface Usage {
  tool_calls: number;
  ms: number;
  models: string[]; // the ones that answered
  failed?: string[]; // the ones that did not
  share_used_up?: boolean; // one visitor may use only a part of the free answers of a day
  waiting_for: WaitingFor;
}

export interface Turn {
  key: string;
  you: string;
  update?: string; // not an answer: news about an order, pushed by the server
  heard?: Heard;
  steps: Step[];
  text: string;
  options?: OfferedDish[];
  preview?: Preview;
  order?: Order;
  usage?: Usage;
  busy: boolean;
  failed?: boolean;
}

interface Saved {
  conversation_id: string;
  messages: {
    role: "user" | "genie";
    content: string;
    extra: Partial<Turn> & { options?: { dishes: OfferedDish[] } };
  }[];
}

/** Yields [event, data] pairs from a server-sent event stream that answers a POST. */
async function* events(reply: Response): AsyncGenerator<[string, any]> {
  const reader = reply.body!.pipeThrough(new TextDecoderStream()).getReader();
  let waiting = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    const blocks = (waiting + value).split("\n\n");
    waiting = blocks.pop()!;
    for (const block of blocks) {
      const event = block.match(/^event: (.*)$/m)?.[1];
      const data = block.match(/^data: (.*)$/m)?.[1];
      if (event && data) yield [event, JSON.parse(data)];
    }
  }
}

function fromSaved(saved: Saved): Turn[] {
  const turns: Turn[] = [];
  for (const { role, content, extra } of saved.messages) {
    if (role === "user") turns.push({ key: crypto.randomUUID(), you: content, steps: [], text: "", busy: false });
    else if (turns.length) {
      const { steps = [], preview, order, usage, options } = extra;
      Object.assign(turns[turns.length - 1], { text: content, steps, preview, order, usage, options: options?.dishes });
    }
  }
  return turns;
}

export interface Chat {
  turns: Turn[];
  ready: boolean;
  busy: boolean;
  waitingFor: WaitingFor;
  send: (text: string, pick?: string) => Promise<string>;
  tell: (update: string) => void;
  startOver: () => void;
}

/** `onCart` and `onOrder` let the bill beside the chat follow what Genie does. */
export function useChat(onCart: (cart: Cart) => void, onOrder: (order: Order) => void): Chat {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [ready, setReady] = useState(false);
  const conversation = useRef<string | null>(null);
  const sending = useRef(false);

  useEffect(() => {
    fetch("/api/chat")
      .then((reply) => (reply.ok ? reply.json() : null))
      .then((saved: Saved | null) => {
        if (!saved || sending.current) return;
        conversation.current = saved.conversation_id;
        setTurns(fromSaved(saved));
      })
      .catch(() => undefined)
      .finally(() => setReady(true));
  }, []);

  const send = useCallback(
    async (text: string, pick?: string): Promise<string> => {
      if (sending.current) return "";
      sending.current = true;
      const key = crypto.randomUUID();
      const change = (edit: (turn: Turn) => Partial<Turn>) =>
        setTurns((all) => all.map((turn) => (turn.key === key ? { ...turn, ...edit(turn) } : turn)));
      setTurns((all) => [...all, { key, you: text, steps: [], text: "", busy: true }]);
      let answer = "";
      try {
        const reply = await fetch("/api/chat", {
          method: "POST",
          headers: HEADERS,
          body: JSON.stringify({ message: text, conversation_id: conversation.current, pick }),
        });
        if (!reply.ok) throw new Error((await reply.json().catch(() => ({}))).message);
        for await (const [event, data] of events(reply)) {
          if (event === "conversation") conversation.current = data.conversation_id;
          else if (event === "heard") change(() => ({ heard: data }));
          else if (event === "step")
            change((turn) => ({ steps: [...turn.steps.filter((step) => step.id !== data.id), data] }));
          else if (event === "token") change((turn) => ({ text: turn.text + data.text }));
          else if (event === "replace") change(() => ({ text: data.text }));
          else if (event === "options") change(() => ({ options: data.dishes }));
          else if (event === "cart") onCart(data);
          else if (event === "preview") change(() => ({ preview: data }));
          else if (event === "order") {
            change(() => ({ order: data }));
            onOrder(data);
          } else if (event === "done") {
            answer = data.reply;
            change(() => ({ text: data.reply, usage: data }));
          } else if (event === "error") change(() => ({ text: data.message, failed: true }));
        }
      } catch (error) {
        const reason = error instanceof Error && error.message ? error.message : "";
        change((turn) => ({
          text: turn.text || reason || "The connection dropped. Nothing was ordered. Send it again.",
          failed: true,
        }));
      } finally {
        change(() => ({ busy: false }));
        sending.current = false;
      }
      return answer;
    },
    [onCart, onOrder],
  );

  const tell = useCallback(
    (update: string) =>
      setTurns((all) => [...all, { key: crypto.randomUUID(), you: "", update, steps: [], text: "", busy: false }]),
    [],
  );

  const startOver = useCallback(() => {
    if (sending.current) return;
    conversation.current = null; // the server opens a new one with the next message
    setTurns([]);
  }, []);

  const last = turns.findLast((turn) => !turn.update);
  return {
    turns,
    ready,
    busy: last?.busy ?? false,
    waitingFor: last?.usage?.waiting_for ?? "nothing",
    send,
    tell,
    startOver,
  };
}
