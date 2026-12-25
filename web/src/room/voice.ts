// Speech in and out, with what the browser already has. Nothing is recorded or sent anywhere by Twiggy.

import { useRef, useState } from "react";

const Recognition = (window as any).SpeechRecognition ?? (window as any).webkitSpeechRecognition;

const PROBLEMS: Record<string, string> = {
  "not-allowed": "Allow the microphone in your browser to order by voice.",
  "no-speech": "I heard nothing. Tap the microphone and try again.",
  network: "Speech needs a connection. Try again or type instead.",
};

/** Indian English hears both English and Hinglish in Latin letters, which is what Genie's rules can read. */
export function useListening(onWords: (words: string) => void) {
  const [listening, setListening] = useState(false);
  const [words, setWords] = useState("");
  const [problem, setProblem] = useState("");
  const session = useRef<any>(null);

  function start() {
    speechSynthesis.cancel();
    const ears = new Recognition();
    session.current = ears;
    ears.lang = "en-IN";
    ears.interimResults = true;
    let heard = "";
    ears.onresult = (event: any) => {
      heard = Array.from(event.results, (result: any) => result[0].transcript).join(" ");
      setWords(heard);
    };
    ears.onerror = (event: any) => setProblem(PROBLEMS[event.error] ?? "");
    ears.onend = () => {
      setListening(false);
      setWords("");
      if (heard.trim()) onWords(heard.trim());
    };
    setProblem("");
    setListening(true);
    ears.start();
  }

  return { supported: Boolean(Recognition), listening, words, problem, start, stop: () => session.current?.stop() };
}

export function speak(text: string): void {
  if (!("speechSynthesis" in window) || !text) return;
  speechSynthesis.cancel();
  const readable = text
    .replace(/₹([\d,]+)/g, "$1 rupees")
    .replace(/\s*TWG-\w+/g, "")
    .replace(/\([^)]*\)/g, "");
  const voice = new SpeechSynthesisUtterance(readable);
  voice.lang = "en-IN";
  voice.voice = speechSynthesis.getVoices().find((v) => v.lang.replace("_", "-") === "en-IN") ?? null;
  speechSynthesis.speak(voice);
}
