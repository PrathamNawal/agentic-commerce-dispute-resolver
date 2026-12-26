'use client';

import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import { api } from '@/lib/api';
import type { AuditEntry } from '@/lib/types';
import { plain, when } from '@/lib/words';
import { ErrorBox, Loading } from './States';

interface Audit { items: AuditEntry[]; chain_ok: boolean }

export function History() {
  const [audit, setAudit] = useState<Audit | null>(null);
  const [error, setError] = useState('');
  const load = useCallback(async () => {
    setError('');
    try { setAudit(await api<Audit>('/v1/audit')); } catch (err) { setError((err as Error).message); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  return (
    <>
      <h1>History</h1>
      {error && <ErrorBox message={error} retry={() => void load()} />}
      {!audit && !error && <Loading />}
      {audit && (
        <>
          <p role="status" className={`notice ${audit.chain_ok ? 'good' : 'bad'}`}>
            {audit.chain_ok ? 'Record chain intact: no entry has been changed or removed.' : 'Record chain is broken: an entry was changed or removed. Tell an admin.'}
          </p>
          {audit.items.length === 0 ? <p className="notice">Nothing recorded yet.</p> : (
            <ul className="audit" aria-label="Audit entries, newest first">
              {[...audit.items].sort((a, b) => b.seq - a.seq).map((e) => (
                <li key={e.seq}>
                  <span className="muted">{when(e.at)}</span>
                  <span><strong>{e.actor}</strong> · {plain(e.action)}
                    {e.case_id && <> · <Link href={`/cases/${e.case_id}`}>{e.case_id}</Link></>}</span>
                  <span className="muted">{Object.entries(e.data).filter(([, v]) => v !== null).map(([k, v]) => `${plain(k)}: ${String(v)}`).join(', ')}</span>
                  <code title={e.hash}>#{e.seq} {e.hash.slice(0, 8)}</code>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </>
  );
}
