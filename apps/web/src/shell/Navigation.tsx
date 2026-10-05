import { useEffect, useMemo, useRef, useState } from "react";

import { loadConfig, loadRuns } from "../workbench/client";

interface Destination {
  readonly url: string;
  readonly label: string;
}

const groups: readonly { readonly label: string; readonly items: readonly Destination[] }[] = [
  {
    label: "Investigate",
    items: [
      { url: "/", label: "Explore" },
      { url: "/queries", label: "Queries" },
    ],
  },
  {
    label: "Research",
    items: [
      { url: "/research", label: "Research studio" },
      { url: "/brain", label: "Company Brain" },
    ],
  },
  {
    label: "Admin",
    items: [
      { url: "/evaluations", label: "Evaluations" },
      { url: "/data-health", label: "Data health" },
      { url: "/settings/sources", label: "Sources" },
    ],
  },
];

/** Pages outside the main navigation that the jump palette can still reach. */
const extras: readonly Destination[] = [
  { url: "/ask", label: "Ask" },
  { url: "/screen", label: "Screen a portfolio" },
  { url: "/watch-targets", label: "Watch targets" },
];

type Connection = "checking" | "ready" | "no-worker" | "offline";

function useConnection(): Connection {
  const [state, setState] = useState<Connection>("checking");
  useEffect(() => {
    let live = true;
    loadConfig()
      .then((config) => live && setState(config.worker_ready ? "ready" : "no-worker"))
      .catch(() => live && setState("offline"));
    return () => {
      live = false;
    };
  }, []);
  return state;
}

const connectionText: Record<Connection, [string, string]> = {
  checking: ["", "Local · checking API…"],
  ready: ["ok", "Local · worker connected"],
  "no-worker": ["warn", "Local · worker unavailable"],
  offline: ["bad", "Local · API unavailable"],
};

function JumpPalette({ onClose }: { readonly onClose: () => void }) {
  const [text, setText] = useState("");
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => input.current?.focus(), []);

  const options = useMemo(() => {
    const needle = text.trim().toLowerCase();
    const pages = [...groups.flatMap((group) => group.items), ...extras]
      .filter((item) => needle === "" || item.label.toLowerCase().includes(needle))
      .map((item) => ({ ...item, hint: "Go to" }));
    // Searching hands the text to Explore's exact-name search; nothing is matched here.
    return needle === ""
      ? pages
      : [...pages, { url: `/?q=${encodeURIComponent(text.trim())}`, label: `Search entities for “${text.trim()}”`, hint: "Explore" }];
  }, [text]);

  return (
    <div className="palette-backdrop" role="presentation" onMouseDown={onClose}>
      <div
        className="palette"
        role="dialog"
        aria-modal="true"
        aria-label="Jump to"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <input
          ref={input}
          value={text}
          placeholder="Search or jump to…"
          aria-label="Search or jump to"
          onChange={(event) => {
            setText(event.target.value);
            setActive(0);
          }}
          onKeyDown={(event) => {
            if (event.key === "Escape") onClose();
            if (event.key === "ArrowDown") {
              event.preventDefault();
              setActive((index) => Math.min(index + 1, options.length - 1));
            }
            if (event.key === "ArrowUp") {
              event.preventDefault();
              setActive((index) => Math.max(index - 1, 0));
            }
            if (event.key === "Enter" && options[active] !== undefined) {
              window.location.assign(options[active].url);
            }
          }}
        />
        <ul role="listbox" aria-label="Destinations">
          {options.map((option, index) => (
            <li key={option.url}>
              <a href={option.url} role="option" aria-selected={index === active}>
                <span>{option.label}</span>
                <small>{option.hint}</small>
              </a>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

export function Navigation() {
  const connection = useConnection();
  const [running, setRunning] = useState(0);
  useEffect(() => {
    let live = true;
    const refresh = () => { void loadRuns().then(runs => {
      if (live) setRunning(runs.filter(run => run.request.workflow !== "brain" && !["completed", "partial", "failed", "cancelled"].includes(run.status)).length);
    }).catch(() => { if (live) setRunning(0); }); };
    refresh();
    const timer = window.setInterval(refresh, 5000);
    return () => { live = false; window.clearInterval(timer); };
  }, []);
  const [jumping, setJumping] = useState(false);
  const [tone, text] = connectionText[connection];

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setJumping((current) => !current);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <nav className="product-nav" aria-label="Main navigation">
      <a className="product-brand" href="/" aria-label="NodeTrust home">
        <span className="brand-symbol" aria-hidden="true">N</span>
        <span>NodeTrust</span>
      </a>
      <button type="button" className="jump-button" onClick={() => setJumping(true)}>
        <span>Search or jump to…</span>
        <kbd>⌘K</kbd>
      </button>
      <div className="nav-groups">
        {groups.map((group) => (
          <div className="nav-group" key={group.label}>
            <span className="nav-group-label">{group.label}</span>
            {group.items.map((item) => (
              <a
                key={item.url}
                href={item.url}
                aria-current={location.pathname === item.url ? "page" : undefined}
              >
                <span className="nav-label">{item.label}</span>
                {item.url === "/research" && running > 0 ? <span className="nav-running">{running} running</span> : null}
              </a>
            ))}
          </div>
        ))}
      </div>
      <div className="nav-footer">
        <span className="local-indicator">
          <i className={`dot ${tone}`} aria-hidden="true" />
          <span>{text}</span>
        </span>
      </div>
      {jumping ? <JumpPalette onClose={() => setJumping(false)} /> : null}
    </nav>
  );
}
