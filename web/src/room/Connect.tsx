import { Check, Copy } from "@phosphor-icons/react";
import { useEffect, useState } from "react";
import { api, type ConnectedApp, message } from "../api";
import Drawer from "../parts/Drawer";

const URL_ = `${location.origin}/mcp`;

const APPS: Record<string, { steps: string[]; copy: string }> = {
  Claude: {
    steps: [
      "On claude.ai open Plugins, press Add, then Add custom connector. In the Android app: Settings, Connectors, +.",
      "Paste this address as the URL. Leave the other settings as they are.",
      "Press Connect, log in here and press Allow. Then tell Claude what you want to eat.",
    ],
    copy: URL_,
  },
  ChatGPT: {
    steps: [
      "In the desktop app choose Codex, open Plugins, press Add, then Add custom MCP server. Or chatgpt.com/plugins, if your plan has it.",
      "Paste this address as the server URL and keep OAuth.",
      "Log in here and press Allow. Then ask for something to eat.",
    ],
    copy: URL_,
  },
  "Claude Code": {
    steps: ["Run this in a terminal.", "Then type /mcp in Claude Code, choose twiggy and log in."],
    copy: `claude mcp add --transport http twiggy ${URL_}`,
  },
  Cursor: {
    steps: ["Put this in ~/.cursor/mcp.json.", "Cursor then shows a Connect button for twiggy."],
    copy: JSON.stringify({ mcpServers: { twiggy: { url: URL_ } } }, null, 2),
  },
};

export default function Connect({ onClose }: { onClose: () => void }) {
  const [app, setApp] = useState("Claude");
  const [connected, setConnected] = useState<ConnectedApp[]>([]);
  const [token, setToken] = useState("");
  const [problem, setProblem] = useState("");
  const { steps, copy } = APPS[app];

  const look = () => api.connectedApps().then(setConnected, () => undefined);
  useEffect(() => void look(), []);

  return (
    <Drawer title="Order from another assistant" onClose={onClose}>
      <div className="form">
        <p className="form-lead">
          Twiggy works inside other AI assistants too. Your diet, allergies and budget apply there, and every order
          starts with a bill for you to check.
        </p>
        <div className="flow-stories" role="group" aria-label="Assistant">
          {Object.keys(APPS).map((name) => (
            <button key={name} aria-pressed={name === app} onClick={() => setApp(name)}>
              {name}
            </button>
          ))}
        </div>
        <ol className="steps">
          {steps.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
        <CopyBox text={copy} />

        {connected.map(({ name, since }) => (
          <p className="connected" key={name}>
            <span>
              <strong>{name}</strong> since{" "}
              {new Date(since).toLocaleDateString("en-IN", { day: "numeric", month: "long" })}
            </span>
            <button className="link" onClick={() => api.disconnect(name).then(look, (e) => setProblem(message(e)))}>
              Disconnect
            </button>
          </p>
        ))}

        <details>
          <summary>For scripts: a token instead of a login</summary>
          {token ? (
            <>
              <p className="form-lead">
                Send it as <code>Authorization: Bearer</code>. It is shown once and works for 90 days. Keep it private.
              </p>
              <CopyBox text={token} />
            </>
          ) : (
            <button
              className="outline"
              onClick={() =>
                api.mcpToken().then(
                  (made) => setToken(made.token),
                  (e) => setProblem(message(e)),
                )
              }
            >
              Create a token
            </button>
          )}
        </details>
        <p className="form-problem" role="alert">
          {problem}
        </p>
      </div>
    </Drawer>
  );
}

export function CopyBox({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  const copy = () =>
    navigator.clipboard.writeText(text).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    });
  return (
    <div className="copy-box">
      <pre>
        <code>{text}</code>
      </pre>
      <button className="outline" onClick={copy}>
        {copied ? <Check size={16} weight="bold" /> : <Copy size={16} />} {copied ? "Copied" : "Copy"}
      </button>
    </div>
  );
}
