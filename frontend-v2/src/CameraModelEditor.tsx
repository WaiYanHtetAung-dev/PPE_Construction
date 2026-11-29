import { useEffect, useRef, useState } from "react";
import { api, ApiError } from "./services/api";

export type CameraAssignment = {
  revision: number;
  model_version: { id: string; model_key: string; version: string } | null;
};

type CatalogPage = {
  items: NonNullable<CameraAssignment["model_version"]>[];
  total: number;
  offset: number;
  limit: number;
};

type Props = {
  catalogPath: string;
  assignmentPath: string;
  assignment: CameraAssignment;
  token: string;
  expireSession: () => void;
  onSaved: (assignment: CameraAssignment) => void;
  onRefreshRequired: (message: string) => void;
  onCancel: () => void;
};

const pageSize = 50;

export default function CameraModelEditor({
  catalogPath, assignmentPath, assignment, token, expireSession, onSaved, onRefreshRequired, onCancel,
}: Props) {
  const [catalog, setCatalog] = useState<CatalogPage | null>(null);
  const [offset, setOffset] = useState(0);
  const [attempt, setAttempt] = useState(0);
  const [selected, setSelected] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const mutation = useRef<AbortController | null>(null);

  useEffect(() => {
    const request = new AbortController();
    const timeout = window.setTimeout(() => request.abort(), 10000);
    let disposed = false;
    api<CatalogPage>(`${catalogPath}?limit=${pageSize}&offset=${offset}`,
      { signal: request.signal }, token)
      .then((result) => {
        if (!disposed) setCatalog(result);
      })
      .catch((err: unknown) => {
        if (disposed) return;
        if (err instanceof ApiError && err.status === 401) expireSession();
        else setError("Could not load eligible model versions.");
      })
      .finally(() => window.clearTimeout(timeout));
    return () => {
      disposed = true;
      window.clearTimeout(timeout);
      request.abort();
    };
  }, [catalogPath, offset, attempt, expireSession, token]);

  useEffect(() => () => {
    mutation.current?.abort();
    mutation.current = null;
  }, []);

  function changePage(next: number) {
    setSelected("");
    setCatalog(null);
    setError("");
    setOffset(next);
    setAttempt((value) => value + 1);
  }

  async function save() {
    if (mutation.current || !catalog?.items.some((model) => model.id === selected)
      || selected === assignment.model_version?.id || !Number.isSafeInteger(assignment.revision)) return;
    const request = new AbortController();
    const timeout = window.setTimeout(() => request.abort(), 10000);
    mutation.current = request;
    setSaving(true);
    try {
      const result = await api<CameraAssignment>(assignmentPath, {
        method: "PUT",
        signal: request.signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ model_version_id: selected, expected_revision: assignment.revision }),
      }, token);
      if (mutation.current === request) onSaved(result);
    } catch (err: unknown) {
      if (mutation.current !== request) return;
      if (err instanceof ApiError && err.status === 401) expireSession();
      else if (err instanceof ApiError && err.status === 409) {
        onRefreshRequired("The assignment changed. Refresh the current assignment before trying again.");
      } else {
        onRefreshRequired("The model change could not be confirmed. Refresh the assignment and eligible versions.");
      }
    } finally {
      window.clearTimeout(timeout);
      if (mutation.current === request) {
        mutation.current = null;
        setSaving(false);
      }
    }
  }

  return (
    <div className="flex flex-col items-start gap-1">
      {error ? (
        <>
          <span role="alert">{error}</span>
          <button type="button" onClick={() => changePage(offset)}>Retry model catalogue</button>
        </>
      ) : !catalog ? <span role="status">Loading eligible model versions…</span> : (
        <>
          {catalog.items.length === 0 ? <span>No eligible versions on this page.</span> : (
            <label>
              Eligible model version
              <select className="ml-2 rounded border px-2 py-1" value={selected} disabled={saving}
                onChange={(event) => setSelected(event.target.value)}>
                <option value="">Select a model</option>
                {catalog.items.map((model) => (
                  <option key={model.id} value={model.id} disabled={model.id === assignment.model_version?.id}>
                    {model.model_key} · Version {model.version}
                  </option>
                ))}
              </select>
            </label>
          )}
          <div className="flex gap-2">
            {catalog.offset > 0 && <button type="button" disabled={saving}
              onClick={() => changePage(Math.max(0, catalog.offset - catalog.limit))}>Previous models</button>}
            {catalog.offset + catalog.limit < catalog.total && <button type="button" disabled={saving}
              onClick={() => changePage(catalog.offset + catalog.limit)}>Next models</button>}
            <button type="button" disabled={!selected || saving} onClick={() => void save()}>
              {saving ? "Saving model…" : "Save model assignment"}
            </button>
          </div>
        </>
      )}
      <button type="button" disabled={saving} onClick={onCancel}>Cancel model change</button>
    </div>
  );
}
