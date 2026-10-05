import { useEffect, useState, type ReactNode } from "react";
import type { ResearchRunRequest } from "../../../../packages/contracts-codegen/generated/typescript/index";
import type { Configuration } from "./client";

export type ResearchSettings = Pick<
  ResearchRunRequest,
  | "source_mode"
  | "urls"
  | "strategy"
  | "model_id"
  | "judge_model_id"
  | "output_mode"
  | "max_seconds"
  | "max_documents"
  | "max_cost_usd"
  | "researcher_instructions"
  | "target_entity_type"
  | "research_focus"
  | "target_entity_ref"
>;
const storageKey = "nodetrust.researcher.defaults.v1";
const defaults: ResearchSettings = {
  source_mode: "urls",
  urls: [],
  strategy: "focused",
  model_id: "codex",
  judge_model_id: "claude",
  output_mode: "preview",
  max_seconds: 300,
  max_documents: 20,
  max_cost_usd: null,
  researcher_instructions: "",
  target_entity_type: "Any",
  target_entity_ref: null,
  research_focus: [],
};

export function useResearchSettings(
  config: Configuration | null,
  sourceMode: ResearchSettings["source_mode"] = "urls",
) {
  const [settings, setSettings] = useState<ResearchSettings>(() => {
    try {
      const saved = JSON.parse(
        localStorage.getItem(storageKey) ?? "null",
      ) as ResearchSettings | null;
      return saved &&
        Array.isArray(saved.urls) &&
        ["urls", "urls_web", "web"].includes(saved.source_mode)
        ? { ...defaults, ...saved, output_mode: "preview" }
        : { ...defaults, source_mode: sourceMode };
    } catch {
      return { ...defaults, source_mode: sourceMode };
    }
  });
  useEffect(() => {
    if (!config) return;
    setSettings((current) => {
      const available = config.models.filter((item) => item.available);
      const researcher =
        available.find((item) => item.id === current.model_id) ?? available[0];
      const judge =
        available.find(
          (item) =>
            item.id === current.judge_model_id &&
            item.provider !== researcher?.provider,
        ) ?? available.find((item) => item.provider !== researcher?.provider);
      return {
        ...current,
        model_id: researcher?.id ?? "",
        judge_model_id: judge?.id ?? "",
      };
    });
  }, [config]);
  return [settings, setSettings] as const;
}

export function ResearchSettingsFields({
  settings,
  onChange,
  config,
  previewOnly = false,
  submitControl,
}: {
  settings: ResearchSettings;
  onChange: (settings: ResearchSettings) => void;
  config: Configuration | null;
  previewOnly?: boolean;
  submitControl?: ReactNode;
}) {
  const [saved, setSaved] = useState(false);
  function change<K extends keyof ResearchSettings>(
    key: K,
    value: ResearchSettings[K],
  ) {
    onChange({ ...settings, [key]: value });
    setSaved(false);
  }
  return (
    <div className="research-settings">
      <fieldset className="focus-row">
        <legend>Focus</legend>
        {(["identity", "roles", "ownership", "transactions", "business", "sanctions", "enforcement", "country"] as const).map(focus => <label className="chip" key={focus}>
          <input type="checkbox" checked={(settings.research_focus ?? []).includes(focus)} onChange={e => change("research_focus", e.target.checked ? [...(settings.research_focus ?? []), focus] : (settings.research_focus ?? []).filter(f => f !== focus))} />{focus}
        </label>)}
      </fieldset>
      {settings.source_mode !== "web" && (
        <label>
          Source URLs · one per line
          <textarea
            required
            rows={2}
            value={settings.urls.join("\n")}
            onChange={(e) => change("urls", e.target.value.split("\n"))}
            placeholder="https://…"
          />
        </label>
      )}
      <div className="settings-toolbar">
      <div className="settings-row compact-settings">
        <div className="segmented-control" role="group" aria-label="Sources">
          {([["web", "Web search"], ["urls", "URLs"], ["urls_web", "URLs + web"]] as const).map(([value, label]) =>
            <button key={value} type="button" aria-pressed={settings.source_mode === value} onClick={() => change("source_mode", value)}>{label}</button>)}
        </div>
        <div className="segmented-control" role="group" aria-label="Strategy">
          {([["focused", "Focused"], ["deep", "Deep"]] as const).map(([value, label]) =>
            <button key={value} type="button" aria-pressed={settings.strategy === value} onClick={() => {
              onChange({ ...settings, strategy: value, max_seconds: value === "deep" ? 1200 : 300, max_documents: value === "deep" ? 80 : 20 }); setSaved(false);
            }}>{label}</button>)}
        </div>
        <span className="pill preview-mode">Evidence preview</span>
      </div>
      <details className="settings-advanced">
        <summary>Models & budget</summary>
        <div className="settings-advanced-body">
        <label>Research target
          <select value={settings.target_entity_type ?? "Any"} onChange={e => change("target_entity_type", e.target.value as ResearchSettings["target_entity_type"])}>
            <option value="Any">Any entity</option><option value="Company">Company</option><option value="Person">Person</option>
          </select>
        </label>
      <label>
        Researcher instructions <span className="muted">(optional)</span>
        <textarea
          rows={2}
          value={settings.researcher_instructions ?? ""}
          onChange={(e) => change("researcher_instructions", e.target.value)}
          placeholder="Focus on ownership changes. Compare dates and highlight conflicting evidence."
          maxLength={4000}
        />
      </label>
        <div className="form-grid">
          <label>
            Research model
            <select
              value={settings.model_id}
              onChange={(e) => {
                const model = config?.models.find(
                  (item) => item.id === e.target.value,
                );
                const judge =
                  config?.models.find(
                    (item) =>
                      item.id === settings.judge_model_id &&
                      item.provider !== model?.provider,
                  ) ??
                  config?.models.find(
                    (item) =>
                      item.available && item.provider !== model?.provider,
                  );
                onChange({
                  ...settings,
                  model_id: e.target.value,
                  judge_model_id: judge?.id ?? "",
                });
                setSaved(false);
              }}
            >
              {config?.models.map((item) => (
                <option
                  key={item.id}
                  value={item.id}
                  disabled={!item.available}
                >
                  {item.model} · {item.provider}
                </option>
              ))}
            </select>
          </label>
          <label>
            Independent judge
            <select
              value={settings.judge_model_id}
              onChange={(e) => change("judge_model_id", e.target.value)}
            >
              {config?.models.map((item) => (
                <option
                  key={item.id}
                  value={item.id}
                  disabled={
                    !item.available ||
                    item.provider ===
                      config.models.find(
                        (model) => model.id === settings.model_id,
                      )?.provider
                  }
                >
                  {item.model} · {item.provider}
                </option>
              ))}
            </select>
          </label>
          <label>
            Time limit (seconds)
            <input
              type="number"
              min={10}
              max={3600}
              required
              value={settings.max_seconds}
              onChange={(e) => change("max_seconds", Number(e.target.value))}
            />
          </label>
          <label>
            Document limit
            <input
              type="number"
              min={1}
              max={150}
              required
              value={settings.max_documents}
              onChange={(e) => change("max_documents", Number(e.target.value))}
            />
          </label>
          <label>
            Paid-model cap (USD)
            <input
              type="number"
              min={0}
              step="0.01"
              value={settings.max_cost_usd ?? ""}
              onChange={(e) =>
                change(
                  "max_cost_usd",
                  e.target.value === "" ? null : Number(e.target.value),
                )
              }
              placeholder="Required for paid models"
            />
          </label>
        </div>
      <div className="action-row">
        <small className="muted">
          {previewOnly
            ? "Limits apply to the entire investigation, including all research tasks."
            : "Saved defaults are reusable by Company Brain on this browser."}
        </small>
        <button
          type="button"
          onClick={() => {
            try {
              localStorage.setItem(storageKey, JSON.stringify(settings));
              setSaved(true);
            } catch {
              setSaved(false);
            }
          }}
        >
          {saved ? "Defaults saved" : "Save as default researcher"}
        </button>
      </div>
        <p className="muted">Preview keeps accepted knowledge unchanged.</p>
        </div>
      </details>
      {submitControl && <div className="settings-submit">{submitControl}</div>}
      </div>
    </div>
  );
}

export function researchPayload(settings: ResearchSettings): ResearchSettings {
  return {
    ...settings,
    urls:
      settings.source_mode === "web"
        ? []
        : settings.urls.map((url) => url.trim()).filter(Boolean),
  };
}
