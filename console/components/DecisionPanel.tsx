'use client';

import { type FormEvent, useState } from 'react';
import { api, ApiError } from '@/lib/api';
import type { CaseDetail, Decision, DecisionBody } from '@/lib/types';
import { DECISIONS, money, outcome } from '@/lib/words';
import { useSession } from './Shell';

export function DecisionPanel({ data, reload }: { data: CaseDetail; reload: () => Promise<void> }) {
  const { me, settings, refreshSettings } = useSession();
  const draftKey = `console.note.${data.id}`;
  const [note, setNote] = useState(() => sessionStorage.getItem(draftKey) ?? '');
  const [editing, setEditing] = useState(false);
  const [decision, setDecision] = useState<Decision | ''>('');
  const [amount, setAmount] = useState(String(data.amount_usd));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [conflict, setConflict] = useState(false);

  const open = data.state === 'awaiting_review';
  const hidden = !!data.suggestion?.hidden;
  const suggested = data.suggestion?.decision;
  const form = editing || hidden; // with the suggestion hidden there is nothing to approve or reject
  const number = Number(amount);
  const amountError = decision === 'refund' && !(number > 0 && number <= data.amount_usd)
    ? `Enter an amount above $0 and at most ${money(data.amount_usd)}, the purchase price.` : '';

  function type(value: string) {
    setNote(value);
    sessionStorage.setItem(draftKey, value);
  }

  async function submit(body: Omit<DecisionBody, 'version'>) {
    setBusy(true);
    setError('');
    setConflict(false);
    try {
      await api(`/v1/cases/${encodeURIComponent(data.id)}/decision`, 'POST', { ...body, note: note.trim() || undefined, version: data.version });
      sessionStorage.removeItem(draftKey);
      setNote('');
      setEditing(false);
      await reload();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setConflict(true);
        await Promise.all([reload(), refreshSettings().catch(() => {})]);
      } else setError((err as Error).message);
    }
    setBusy(false);
  }

  function saveForm(e: FormEvent) {
    e.preventDefault();
    if (!decision || !note.trim()) return setError('Choose a decision and write a note.');
    if (amountError) return setError(amountError);
    void submit({ action: 'edit', decision, ...(decision === 'refund' && { amount_usd: number }) });
  }

  const conflictNotice = conflict && (
    <div role="alert" className="notice warn">
      <p>Someone else decided or changed this case first, so your choice was not saved. The case has been reloaded.</p>
      {!open && note && <p>Your note, not saved: &ldquo;{note}&rdquo;</p>}
    </div>
  );

  if (!open) return conflictNotice || null;
  if (me.role === 'viewer') {
    return <p className="notice">You are signed in as a viewer. A reviewer or admin has to decide this case.</p>;
  }

  const says = (d: Decision, value: number) => outcome(d, value, settings.kill_switch, settings.automation_level);

  return (
    <section aria-labelledby="yours" className="decide">
      <h2 id="yours">Your decision</h2>
      {conflictNotice}
      {!form && suggested && (
        <p className="effect"><strong>Approve:</strong> {says(suggested, data.suggestion?.amount_usd ?? data.amount_usd)}<br />
          <strong>Reject:</strong> Discards the suggestion and closes the case as rejected. No money moves.</p>
      )}
      <form onSubmit={saveForm} noValidate>
        {form && (
          <>
            <fieldset>
              <legend>Decision</legend>
              {(Object.keys(DECISIONS) as Decision[]).map((d) => (
                <label key={d} className="inline">
                  <input type="radio" name="decision" checked={decision === d} onChange={() => setDecision(d)} /> {DECISIONS[d]}
                </label>
              ))}
            </fieldset>
            {decision === 'refund' && (
              <label>Refund amount (USD)
                <input type="number" inputMode="decimal" step="0.01" min="0.01" max={data.amount_usd} value={amount}
                  onChange={(e) => setAmount(e.target.value)} aria-invalid={!!amountError} />
              </label>
            )}
            {amountError && <p className="error">{amountError}</p>}
          </>
        )}
        <label>{form ? 'Note (required)' : 'Note (optional)'}
          <textarea value={note} onChange={(e) => type(e.target.value)} rows={3} required={form} placeholder="Why you decided this" />
        </label>
        {form && decision && !amountError && <p className="effect"><strong>Saving:</strong> {says(decision, number)}</p>}
        <div className="buttons">
          {form ? (
            <>
              <button className="primary" disabled={busy || !decision || !note.trim() || !!amountError}>Save decision</button>
              {!hidden && <button type="button" onClick={() => { setEditing(false); setError(''); }}>Cancel</button>}
            </>
          ) : (
            <>
              <button type="button" className="primary" disabled={busy || !suggested} onClick={() => void submit({ action: 'approve' })}>Approve</button>
              <button type="button" disabled={busy} onClick={() => setEditing(true)}>Edit</button>
              <button type="button" disabled={busy} onClick={() => void submit({ action: 'reject' })}>Reject</button>
            </>
          )}
        </div>
        {error && <p role="alert" className="error">{error}</p>}
      </form>
    </section>
  );
}
