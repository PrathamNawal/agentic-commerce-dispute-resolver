'use client';

import { type FormEvent, useCallback, useEffect, useState } from 'react';
import { api } from '@/lib/api';

interface Person { username: string; role: string }

/** Who can sign in. A code is shown once, when the person is added. */
export function People() {
  const [people, setPeople] = useState<Person[]>([]);
  const [name, setName] = useState('');
  const [role, setRole] = useState('reviewer');
  const [made, setMade] = useState<(Person & { code: string }) | null>(null);
  const [error, setError] = useState('');
  const load = useCallback(async () => {
    try { setPeople((await api<{ items: Person[] }>('/v1/users')).items); } catch (err) { setError((err as Error).message); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function change(action: () => Promise<void>) {
    setError('');
    setMade(null);
    try { await action(); } catch (err) { setError((err as Error).message); }
    await load();
  }
  const add = (e: FormEvent) => {
    e.preventDefault();
    void change(async () => { setMade(await api('/v1/users', 'POST', { username: name, role })); setName(''); });
  };

  return (
    <section aria-labelledby="people">
      <h2 id="people">People</h2>
      {error && <p role="alert" className="notice bad">{error}</p>}
      {made && (
        <p role="status" className="notice">
          Send {made.username} this sign-in code now. It is not shown again: <code>{made.code}</code>
        </p>
      )}
      <ul>
        {people.map((p) => (
          <li key={p.username}>
            {p.username} · {p.role}{' '}
            {p.username !== 'admin' && (
              <button aria-label={`Remove ${p.username}`} onClick={() => void change(async () => { await api(`/v1/users/${encodeURIComponent(p.username)}`, 'DELETE'); })}>Remove</button>
            )}
          </li>
        ))}
      </ul>
      <form onSubmit={add}>
        <label>New person&apos;s name<input value={name} onChange={(e) => setName(e.target.value.toLowerCase())} required minLength={2} maxLength={40} pattern="[a-z0-9][a-z0-9._\-]+" title="Small letters, numbers, dots and dashes" autoComplete="off" /></label>
        <label>Their role
          <select value={role} onChange={(e) => setRole(e.target.value)}>
            <option value="viewer">Viewer: look only</option>
            <option value="reviewer">Reviewer: decide cases</option>
            <option value="admin">Admin: decide cases and change settings</option>
          </select>
        </label>
        <button>Add person</button>
      </form>
    </section>
  );
}
