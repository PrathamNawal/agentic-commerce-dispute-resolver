'use client';

import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import { api, watchEvents } from '@/lib/api';
import type { CaseDetail, CaseEvent, Decision } from '@/lib/types';
import { DECISIONS, money, plain, STATES, when, whyReview } from '@/lib/words';
import { DecisionPanel } from './DecisionPanel';
import { useSession } from './Shell';
import { ErrorBox, Loading } from './States';

const STEPS: Record<string, string> = { intake: 'Read the complaint', policy: 'Matched a policy', resolution: 'Drafted a suggestion' };

function stepText(e: CaseEvent): [string, string] {
  const step = String(e.data.step ?? '');
  const out = (e.data.output ?? {}) as Record<string, unknown>;
  switch (e.type) {
    case 'queued': return ['Case queued', ''];
    case 'step_started': return [`Started: ${plain(step)}`, ''];
    case 'step_finished': return [STEPS[step] ?? plain(step), String(out.summary ?? out.applicable_policy ?? out.rationale ?? '')];
    case 'escalated': return ['Sent to a person', whyReview((e.data.rules_fired ?? []) as string[]).join(' ')];
    case 'failed': return ['Failed', String(e.data.message ?? '')];
    case 'decided': return [`Decided by ${String(e.data.by ?? 'a person')}`, plain(String(e.data.action ?? ''))];
    case 'refund_sent': return ['Refund sent', typeof e.data.amount_usd === 'number' ? money(e.data.amount_usd) : ''];
    default: return [plain(e.type), ''];
  }
}

export function CaseView({ id }: { id: string }) {
  const { me, settings } = useSession();
  const [data, setData] = useState<CaseDetail | null>(null);
  const [events, setEvents] = useState<CaseEvent[]>([]);
  const [live, setLive] = useState(false);
  const [error, setError] = useState('');
  const [retryError, setRetryError] = useState('');

  const merge = useCallback((more: CaseEvent[]) => setEvents((old) => {
    const bySeq = new Map(old.map((e) => [e.seq, e]));
    for (const e of more) bySeq.set(e.seq, e);
    return [...bySeq.values()].sort((a, b) => a.seq - b.seq);
  }), []);

  const load = useCallback(async () => {
    try {
      const next = await api<CaseDetail>(`/v1/cases/${encodeURIComponent(id)}`);
      setData(next);
      merge(next.events);
      setError('');
    } catch (err) { setError((err as Error).message); }
  }, [id, merge]);

  // The level changes what the server hides, so reload when it changes.
  useEffect(() => { void load(); }, [load, settings.automation_level]);

  useEffect(() => {
    let seen = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const stop = watchEvents(id, (e) => {
      merge([e]);
      if (e.seq <= seen) return;
      seen = e.seq;
      clearTimeout(timer);
      timer = setTimeout(() => void load(), 150); // a new step can change state, version and suggestion
    }, setLive);
    return () => { clearTimeout(timer); stop(); };
  }, [id, load, merge]);

  async function retry() {
    setRetryError('');
    try { await api(`/v1/cases/${encodeURIComponent(id)}/retry`, 'POST'); } catch (err) { setRetryError((err as Error).message); }
    await load();
  }

  if (!data) return error ? <ErrorBox message={error} retry={() => void load()} /> : <Loading />;
  const { record, suggestion, risk, human_decision: human } = data;
  const policy = [...events].reverse().find((e) => e.type === 'step_finished' && e.data.step === 'policy')?.data.output as
    { applicable_policy?: string; policy_source?: string; confidence?: string } | undefined;

  return (
    <>
      <p><Link href="/">← Queue</Link></p>
      <div className="bar">
        <h1>{data.item} · {money(data.amount_usd)}</h1>
        <span className={`tag ${data.state}`}>{STATES[data.state]}</span>
      </div>
      <p className="muted">{data.merchant} · {data.external_id} · bought {when(record.transaction.purchased_at)}</p>
      {error && <ErrorBox message={error} retry={() => void load()} />}

      <div className="case">
        <div>
          <section aria-labelledby="complaint">
            <h2 id="complaint">Buyer&rsquo;s complaint</h2>
            <p>{record.dispute_reason}</p>
          </section>
          <section aria-labelledby="actions">
            <h2 id="actions">What the shopping agent did</h2>
            <p className="muted">{record.buyer_agent}</p>
            <ol>{record.agent_action_log.map((line) => <li key={line}>{line}</li>)}</ol>
          </section>
          <section aria-labelledby="steps" className="log">
            <h2 id="steps">Steps <span className="muted small">{live ? '● live' : 'reconnecting…'}</span></h2>
            <ol className="steps" aria-live="polite">
              {events.map((e) => {
                // Shadow level: never print the suggestion, even if the service sends it.
                const [title, text] = stepText(suggestion?.hidden && e.data.step === 'resolution' ? { ...e, data: { step: e.data.step } } : e);
                return <li key={e.seq}><strong>{title}</strong>{text && <span>{text}</span>}</li>;
              })}
            </ol>
          </section>
        </div>

        <div>
          {data.state === 'awaiting_review' && (
            <section aria-labelledby="why" className="why-box">
              <h2 id="why">Why a person is needed</h2>
              <ul>{whyReview(data.rules_fired).map((w) => <li key={w}>{w}</li>)}</ul>
            </section>
          )}
          <section aria-labelledby="suggestion">
            <h2 id="suggestion">Suggestion</h2>
            {suggestion?.hidden ? (
              <p>Hidden until you decide (shadow level), so your judgement stays your own.</p>
            ) : suggestion?.decision ? (
              <>
                <p className="big">{DECISIONS[suggestion.decision]}{suggestion.decision === 'refund' && ` of ${money(suggestion.amount_usd ?? data.amount_usd)}`}</p>
                <p>{suggestion.rationale}</p>
                {suggestion.buyer_response_draft && (
                  <details><summary>Draft reply to the buyer (not sent from here)</summary><p>{suggestion.buyer_response_draft}</p></details>
                )}
              </>
            ) : <p className="muted">No suggestion yet.</p>}
            <dl className="facts">
              <dt>Policy used</dt>
              <dd>{policy?.applicable_policy ? `${policy.applicable_policy} (${policy.policy_source}, ${policy.confidence} confidence)` : 'Not matched yet'}</dd>
              <dt>Risk score</dt>
              <dd>{risk ? <>{Math.round(risk.score * 100)} out of 100. <span className="muted">Advice only: the model learned from made-up data.</span></> : 'Not scored'}</dd>
              {data.agent_mode === 'scripted' && <><dt>Agents</dt><dd>Scripted demo answers, no AI model was called.</dd></>}
            </dl>
          </section>

          {human && (
            <section aria-labelledby="decided">
              <h2 id="decided">Decision</h2>
              <p>
                {plain(String(human.action))}
                {typeof human.decision === 'string' && `: ${DECISIONS[human.decision as Decision] ?? human.decision}`}
                {typeof human.amount_usd === 'number' && ` of ${money(human.amount_usd)}`}
                {typeof human.by === 'string' && ` by ${human.by}`}
              </p>
              {typeof human.note === 'string' && human.note && <p>&ldquo;{human.note}&rdquo;</p>}
              <p className="muted">{data.refund ? 'Refund sent.' : 'No refund has been sent.'}</p>
            </section>
          )}

          <DecisionPanel data={data} reload={load} />

          {data.state === 'failed' && (
            <section>
              <p>The agents could not finish this case.</p>
              {me.role !== 'viewer' && <button className="primary" onClick={() => void retry()}>Retry</button>}
              {retryError && <p role="alert" className="error">{retryError}</p>}
            </section>
          )}
        </div>
      </div>
    </>
  );
}
