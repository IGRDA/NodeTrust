import { useDismiss } from "../shell/useDismiss";
import { nowPosition, type TemporalPosition } from "./dataSource";

interface TemporalControlsProps {
  readonly value: TemporalPosition;
  readonly onChange: (position: TemporalPosition) => void;
}

/**
 * DOM-003's two independent clocks, analyst-adjustable. Both default to now (`dataSource.ts`
 * always sends both on every read regardless of this control existing), but "what was true
 * then" and "what we believed then" are separately meaningful questions an analyst needs to
 * be able to ask — not just observe as an always-current default.
 */
function toInputValue(iso: string): string {
  // `datetime-local` wants "YYYY-MM-DDTHH:mm" with no timezone suffix.
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return "";
  return parsed.toISOString().slice(0, 16);
}

function toIso(inputValue: string): string | null {
  if (inputValue === "") return null;
  const parsed = new Date(inputValue);
  if (Number.isNaN(parsed.getTime())) return null;
  return parsed.toISOString();
}

/** "Now" means within a few minutes of the page's clock; anything else names its instant. */
function isRecent(iso: string): boolean {
  const parsed = new Date(iso).getTime();
  return !Number.isNaN(parsed) && Math.abs(Date.now() - parsed) < 5 * 60_000;
}

function summary(value: TemporalPosition): { readonly label: string; readonly current: boolean } {
  const worldNow = isRecent(value.worldAsOf);
  const beliefNow = isRecent(value.beliefAsOf);
  if (worldNow && beliefNow) return { label: "As of now", current: true };
  const day = (iso: string) => toInputValue(iso).slice(0, 10);
  if (day(value.worldAsOf) === day(value.beliefAsOf)) {
    return { label: `As of ${day(value.worldAsOf)}`, current: false };
  }
  return {
    label: `World ${worldNow ? "now" : day(value.worldAsOf)} · belief ${beliefNow ? "now" : day(value.beliefAsOf)}`,
    current: false,
  };
}

export function TemporalControls({ value, onChange }: TemporalControlsProps) {
  const { label, current } = summary(value);
  const ref = useDismiss();
  return (
    <details ref={ref} className="popover time-popover" data-testid="temporal-controls">
      <summary className="time-summary" data-testid="temporal-toggle">
        <i className={`dot ${current ? "ok" : "warn"}`} aria-hidden="true" />
        <span>{label}</span>
        <span className="mono">world · belief</span>
      </summary>
      <fieldset className="popover-panel temporal-controls">
        <legend className="visually-hidden">Temporal position</legend>
        <div className="popover-title">
          <strong>Temporal position</strong>
          <span>What was true then, and what we believed then, are separate questions.</span>
        </div>
        <label htmlFor="world-as-of">
          World as of
          <input
            id="world-as-of"
            type="datetime-local"
            data-testid="world-as-of"
            value={toInputValue(value.worldAsOf)}
            onChange={(event) => {
              const iso = toIso(event.target.value);
              if (iso !== null) onChange({ ...value, worldAsOf: iso });
            }}
          />
        </label>
        <label htmlFor="belief-as-of">
          Belief as of
          <input
            id="belief-as-of"
            type="datetime-local"
            data-testid="belief-as-of"
            value={toInputValue(value.beliefAsOf)}
            onChange={(event) => {
              const iso = toIso(event.target.value);
              if (iso !== null) onChange({ ...value, beliefAsOf: iso });
            }}
          />
        </label>
        <div className="popover-actions">
          <button
            type="button"
            className="btn"
            data-testid="temporal-reset"
            onClick={() => onChange(nowPosition())}
          >
            Reset to now
          </button>
        </div>
      </fieldset>
    </details>
  );
}
