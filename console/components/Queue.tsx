'use client';

import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '@/lib/api';
import type { CaseState, CaseSummary } from '@/lib/types';
import { money, STATES, whyReview } from '@/lib/words';
import { useSession } from './Shell';
import { ErrorBox, Loading } from './States';

const PAGE = 20;
interface Page { items: CaseSummary[]; next_cursor: string | null }
const waitingFirst = (items: CaseSummary[]) =>
  [...items].sort((a, b) => Number(b.state === 'awaiting_review') - Number(a.state === 'awaiting_review'));

export function Queue() {
  const shadow = useSession().settings.automation_level === 'shadow';
  const [filter, setFilter] = useState<CaseState | ''>('awaiting_review');
  const [page, setPage] = useState<Page | null>(null);
  const [error, setError] = useState('');
  const list = useRef<HTMLUListElement>(null);
  const request = useRef(0);

  const load = useCallback(async (cursor?: string) => {
    const mine = ++request.current;
    setError('');
    if (!cursor) setPage(null);
    const query = new URLSearchParams({ limit: String(PAGE), ...(filter && { state: filter }), ...(cursor && { cursor }) });
    try {
      const next = await api<Page>(`/v1/cases?${query}`);
      if (mine !== request.current) return;
      setPage((old) => ({ items: cursor && old ? [...old.items, ...next.items] : next.items, next_cursor: next.next_cursor }));
    } catch (err) { if (mine === request.current) setError((err as Error).message); }
  }, [filter]);

  useEffect(() => { void load(); }, [load]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (!['j', 'k'].includes(e.key) || (e.target as HTMLElement).closest('input, textarea, select, dialog')) return;
      const links = [...(list.current?.querySelectorAll('a') ?? [])];
      const at = links.indexOf(document.activeElement as HTMLAnchorElement);
      const next = at < 0 ? 0 : at + (e.key === 'j' ? 1 : -1);
      links[Math.max(0, Math.min(links.length - 1, next))]?.focus();
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  return (
    <>
      <div className="bar">
        <h1>Queue</h1>
        <label className="inline">Show
          <select value={filter} onChange={(e) => setFilter(e.target.value as CaseState | '')}>
            <option value="awaiting_review">Needs review</option>
            <option value="">All cases</option>
            {Object.entries(STATES).filter(([k]) => k !== 'awaiting_review').map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        <button onClick={() => void load()}>Refresh</button>
      </div>
      <p className="muted">Open a case, read the evidence, then record your decision. <kbd>j</kbd> <kbd>k</kbd> move, <kbd>Enter</kbd> opens.</p>
      {error && <ErrorBox message={error} retry={() => void load()} />}
      {!page && !error && <Loading />}
      {page?.items.length === 0 && (
        <p className="notice">{filter === 'awaiting_review' ? 'Nothing is waiting for you.' : 'No cases match this filter.'}</p>
      )}
      {!!page?.items.length && (
        <ul className="queue" ref={list} aria-label="Cases">
          {waitingFirst(page.items).map((c) => (
            <li key={c.id}>
              <Link href={`/cases/${c.id}`}>
                <span className="title"><strong>{c.item}</strong> <span className="muted">{c.merchant} · {c.external_id}</span></span>
                <span className="amount">{money(c.amount_usd)}</span>
                <span className={`tag ${c.state}`}>{STATES[c.state]}</span>
                <span className="why">{c.state === 'awaiting_review' ? whyReview(c.rules_fired, shadow).join(' ') : ''}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
      {page?.next_cursor && <button onClick={() => void load(page.next_cursor!)}>Load more</button>}
    </>
  );
}
