'use client';

import { type FormEvent, useEffect, useRef, useState } from 'react';
import { api, ApiError } from '@/lib/api';
import type { CaseDetail, Decision, DecisionBody } from '@/lib/types';
import { DECISIONS, money, outcome } from '@/lib/words';
import { useSession } from './Shell';

interface Props { data: CaseDetail; hidden: boolean; reload: () => Promise<void>; deciding: (on: boolean) => void }

export function DecisionPanel({ data, hidden, reload, deciding }: Props) {
  const { me, settings, refreshSettings } = useSession();
  const draftKey = `console.note.${me.sub}.${data.id}`; // per person, so a shared tab does not pass notes on
  const [note, setNote] = useState(() => sessionStorage.getItem(draftKey) ?? '');
  const [editing, setEditing] = useState(false);
  const [decision, setDecision] = useState<Decision | ''>('');
  const limit = Math.min(data.amount_usd ?? 0, data.order?.left_usd ?? Infinity); // other cases about this order use up the same money
  const [amount, setAmount] = useState(String(limit));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [conflict, setConflict] = useState(false);

  const open = data.state === 'awaiting_review';
  const suggested = data.suggestion?.decision;
  const form = editing || hidden; // with the suggestion hidden there is nothing to approve or reject
  const number = Number(amount);
  const fits = (value: number) => value > 0 && value <= limit;
  const amountError = decision !== 'refund' || (fits(number) && Math.abs(number * 100 - Math.round(number * 100)) < 1e-6) ? ''
    : `Enter an amount above $0 and at most ${money(limit)}, what can still be refunded, in whole cents.`;
  const suggestedAmount = data.suggestion?.amount_usd ?? data.amount_usd;
  const unfit = suggested === 'refund' && !fits(suggestedAmount);

  // Edit and Cancel swap the buttons; keep keyboard focus on something that makes sense.
  const formRef = useRef<HTMLFormElement>(null);
  const toggled = useRef(false);
  useEffect(() => {
    if (!toggled.current) return;
    toggled.current = false;
    formRef.current?.querySelector<HTMLElement>(editing ? 'input' : '[data-edit]')?.focus();
  }, [editing]);
  function edit(on: boolean) {
    toggled.current = true;
    setEditing(on);
    setError('');
  }

  function type(value: string) {
    setNote(value);
    sessionStorage.setItem(draftKey, value);
  }

  async function submit(body: Omit<DecisionBody, 'version'>) {
    setBusy(true);
    setError('');
    setConflict(false);
    deciding(true);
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
      } else {
        deciding(false);
        setError((err as Error).message);
      }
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

  if (!open) {
    if (conflictNotice) return conflictNotice;
    // The live stream can show someone else's decision while you are still writing.
    const lost = !busy && note.trim() && data.human_decision && data.human_decision.note !== note.trim();
    return lost ? <div role="alert" className="notice warn"><p>This case was decided while you were writing.</p><p>Your note, not saved: &ldquo;{note}&rdquo;</p></div> : null;
  }
  if (me.role === 'viewer') {
    return <p className="notice">You are signed in as a viewer. A reviewer or admin has to decide this case.</p>;
  }

  const says = (d: Decision, value: number) => outcome(d, value, settings.kill_switch, settings.automation_level);

  return (
    <section aria-labelledby="yours" className="decide">
      <h2 id="yours">Your decision</h2>
      {conflictNotice}
      {!form && suggested && (
        <p className="effect"><strong>Approve:</strong> {unfit ? 'Not possible: the suggested refund is more than can still be refunded or not a valid amount. Use Edit.' : says(suggested, suggestedAmount)}<br />
          <strong>Edit:</strong> Choose a different outcome.<br />
          <strong>Reject:</strong> Closes the case with no refund and no replacement. No money moves.</p>
      )}
      <form ref={formRef} onSubmit={saveForm} noValidate>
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
                <input type="number" inputMode="decimal" step="0.01" min="0.01" max={limit} value={amount}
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
              {!hidden && <button type="button" onClick={() => edit(false)}>Cancel</button>}
            </>
          ) : (
            <>
              <button type="button" className="primary" disabled={busy || !suggested || unfit} onClick={() => void submit({ action: 'approve' })}>Approve</button>
              <button type="button" data-edit disabled={busy} onClick={() => edit(true)}>Edit</button>
              <button type="button" disabled={busy} onClick={() => void submit({ action: 'reject' })}>Reject</button>
            </>
          )}
        </div>
        {error && <p role="alert" className="error">{error}</p>}
      </form>
    </section>
  );
}
