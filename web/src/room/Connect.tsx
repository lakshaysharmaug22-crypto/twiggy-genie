import { Check, Copy } from "@phosphor-icons/react";
import { useState } from "react";
import { api, message } from "../api";
import Drawer from "../parts/Drawer";

const URL_ = `${location.origin}/mcp`;

const CLIENTS: Record<string, { where: string; text: (token: string) => string }> = {
  "Claude Code": {
    where: "Run this in a terminal.",
    text: (token) => `claude mcp add --transport http twiggy ${URL_} --header "Authorization: Bearer ${token}"`,
  },
  Cursor: {
    where: "Put this in ~/.cursor/mcp.json and restart Cursor.",
    text: (token) =>
      JSON.stringify({ mcpServers: { twiggy: { url: URL_, headers: { Authorization: `Bearer ${token}` } } } }, null, 2),
  },
  "Claude Desktop": {
    where: "Settings, Developer, Edit config. Needs Node.js on your computer.",
    text: (token) =>
      JSON.stringify(
        {
          mcpServers: {
            twiggy: {
              command: "npx",
              args: ["-y", "mcp-remote", URL_, "--header", "Authorization:${TWIGGY}"],
              env: { TWIGGY: `Bearer ${token}` },
            },
          },
        },
        null,
        2,
      ),
  },
  "MCP Inspector": {
    where: "Lists the eight tools in your terminal.",
    text: (token) =>
      `npx @modelcontextprotocol/inspector --cli ${URL_} --transport http --method tools/list --header "Authorization: Bearer ${token}"`,
  },
};

export default function Connect({ onClose }: { onClose: () => void }) {
  const [token, setToken] = useState("");
  const [client, setClient] = useState("Claude Code");
  const [problem, setProblem] = useState("");
  const { where, text } = CLIENTS[client];

  return (
    <Drawer title="Order from another assistant" onClose={onClose}>
      <div className="form">
        <p className="form-lead">
          Any MCP app can use Twiggy with your token. It gets your diet, allergies and budget rules, and it still needs
          your yes to order.
        </p>
        {!token ? (
          <button
            className="primary"
            onClick={() => api.mcpToken().then((made) => setToken(made.token), (error) => setProblem(message(error)))}
          >
            Create a token
          </button>
        ) : (
          <>
            <p className="form-lead">This token is shown once and works for 90 days. Keep it private.</p>
            <CopyBox text={token} />
            <div className="flow-stories" role="group" aria-label="Assistant">
              {Object.keys(CLIENTS).map((name) => (
                <button key={name} aria-pressed={name === client} onClick={() => setClient(name)}>
                  {name}
                </button>
              ))}
            </div>
            <p className="form-lead">{where}</p>
            <CopyBox text={text(token)} />
          </>
        )}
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
