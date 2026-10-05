import { useCallback, useEffect, useState, type FormEvent } from "react";

import type { TemporalPosition, WorkspaceMode } from "./dataSource";
import {
  deleteInvestigation,
  listInvestigations,
  saveInvestigation,
  storageAvailable,
  type SavedInvestigation,
} from "./investigationStore";

interface InvestigationsProps {
  readonly mode: WorkspaceMode;
  readonly policyRevision: number | null;
  readonly nodeRefs: readonly string[];
  readonly selectedRef: string | null;
  readonly position: TemporalPosition;
  readonly restoring: boolean;
  readonly onNew: () => void;
  readonly onOpen: (investigation: SavedInvestigation) => void;
}

function when(saved: string): string {
  if (saved === "") return "";
  const parsed = new Date(saved);
  return Number.isNaN(parsed.getTime()) ? "" : parsed.toLocaleString();
}

export function Investigations({
  mode, policyRevision, nodeRefs, selectedRef, position, restoring, onOpen, onNew,
}: InvestigationsProps) {
  const [name, setName] = useState("");
  const [saved, setSaved] = useState<readonly SavedInvestigation[]>([]);
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [available, setAvailable] = useState(true);

  const refresh = useCallback(() => setSaved(listInvestigations()), []);

  useEffect(() => {
    setAvailable(storageAvailable());
    refresh();
  }, [refresh]);

  // Reset transient notices when the workspace is mounted.
  useEffect(() => {
    setNote(null);
    setOpen(false);
  }, [mode]);

  const submit = useCallback(
    (event: FormEvent) => {
      event.preventDefault();
      if (nodeRefs.length === 0) {
        setNote("There is nothing on the canvas to save.");
        return;
      }
      const record = saveInvestigation({
        name,
        mode,
        policy_revision: policyRevision,
        node_refs: nodeRefs,
        selected_ref: selectedRef,
        world_at: position.worldAsOf,
        belief_at: position.beliefAsOf,
      });
      if (record === null) {
        setNote(
          name.trim() === ""
            ? "Give the investigation a name."
            : "This browser is not storing site data, so nothing was saved.",
        );
        return;
      }
      setNote(`Saved “${record.name}” — ${record.node_refs.length} entities.`);
      setName(record.name);
      refresh();
    },
    [mode, policyRevision, name, nodeRefs, position, refresh, selectedRef],
  );

  const remove = useCallback(
    (investigation: SavedInvestigation) => {
      if (!deleteInvestigation(investigation.id)) {
        setNote("This browser is not storing site data, so nothing was deleted.");
        return;
      }
      setNote(`Deleted “${investigation.name}”.`);
      refresh();
    },
    [refresh],
  );

  return (
    <div className="investigations" data-testid="investigations">
      <form className="investigation-save" onSubmit={submit}>
        <label htmlFor="investigation-name" className="visually-hidden">Investigation name</label>
        <input
          id="investigation-name"
          value={name}
          autoComplete="off"
          placeholder="Untitled investigation"
          data-testid="investigation-name"
          onChange={(event) => setName(event.target.value)}
        />
        <button type="submit" className="btn ink" data-testid="investigation-save" disabled={!available}>
          Save
        </button>
      </form>

      <button
        type="button"
        className="btn ghost"
        aria-expanded={open}
        aria-label="Saved investigations"
        title={`${saved.length} saved investigations`}
        data-testid="investigation-list-toggle"
        onClick={() => {
          refresh();
          setOpen((current) => !current);
        }}
      >
        <span className="visually-hidden" data-testid="investigation-count">{saved.length}</span> ▾
      </button>

      {restoring ? (
        <span className="investigation-note" role="status" data-testid="investigation-restoring">
          Re-fetching the saved working set…
        </span>
      ) : note !== null ? (
        <span className="investigation-note" role="status" data-testid="investigation-note">
          {note}
        </span>
      ) : null}

      {!available ? (
        <span className="investigation-note warn" role="status">
          This browser is not storing site data. The workspace still works; investigations cannot
          be kept.
        </span>
      ) : null}

      {open ? (
        <div className="investigation-list" data-testid="investigation-list">
          {saved.length === 0 ? (
            <p className="empty">No investigation has been saved yet.</p>
          ) : (
            <ul>
              {saved.map((investigation) => (
                <li key={investigation.id} data-testid="investigation-item">
                  <span className="investigation-meta">
                    <strong>{investigation.name}</strong>
                    <span>
                      {/* The mode is part of the identity of a saved set: the refs only mean
                          something to the source they came from. */}
                      <em className={`investigation-mode ${investigation.mode}`}>
                        real data
                      </em>
                      {" · "}
                      {investigation.node_refs.length} entities
                      {when(investigation.saved_at) === ""
                        ? ""
                        : ` · ${when(investigation.saved_at)}`}
                    </span>
                  </span>
                  <button
                    type="button"
                    className="btn"
                    data-testid="investigation-open"
                    onClick={() => {
                      setOpen(false);
                      setNote(null);
                      setName(investigation.name);
                      onOpen(investigation);
                    }}
                  >
                    Open
                  </button>
                  <button
                    type="button"
                    className="btn danger"
                    aria-label={`Delete ${investigation.name}`}
                    data-testid="investigation-delete"
                    onClick={() => remove(investigation)}
                  >
                    Delete
                  </button>
                </li>
              ))}
            </ul>
          )}
          <button type="button" className="menu-item new-investigation" onClick={() => { setName(""); setNote(null); setOpen(false); onNew(); }}>+ New empty investigation</button>
        </div>
      ) : null}
    </div>
  );
}
