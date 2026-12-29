'use client';

import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { createContext, type FormEvent, type ReactNode, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { api } from '@/lib/api';
import { getToken, onAuthChange, signIn, signOut, USES_CODES } from '@/lib/auth';
import type { Me, Settings } from '@/lib/types';
import { ErrorBox, Loading } from './States';

interface Session { me: Me; settings: Settings; setSettings: (s: Settings) => void; refreshSettings: () => Promise<void> }
const SessionContext = createContext<Session | null>(null);
export const useSession = () => useContext(SessionContext)!;

const NAV = [['/', 'Queue'], ['/history', 'History'], ['/settings', 'Settings']] as const;

function SignIn({ expired }: { expired: boolean }) {
  const [name, setName] = useState('');
  const [role, setRole] = useState(USES_CODES ? '' : 'reviewer'); // or the sign-in code
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError('');
    try { await signIn(name.trim(), role); } catch (err) { setError((err as Error).message); setBusy(false); }
  }
  return (
    <main className="signin">
      <h1>Dispute console</h1>
      <p className="notice">{USES_CODES
        ? 'A personal project with made-up cases: no real shop, buyers or money. Signing in can take a minute while the free server wakes up.'
        : 'Demo sign-in: pick any name and role. No password, made-up data only.'}</p>
      {expired && <p role="alert" className="notice warn">Your session expired. Sign in again to carry on.</p>}
      <form onSubmit={submit}>
        <label>Your name<input value={name} onChange={(e) => setName(e.target.value)} required autoFocus autoComplete="off" /></label>
        {USES_CODES ? (
          <label>Sign-in code<input type="password" value={role} onChange={(e) => setRole(e.target.value.trim())} required autoComplete="current-password" /></label>
        ) : <label>Role
          <select value={role} onChange={(e) => setRole(e.target.value)}>
            <option value="viewer">Viewer: look only</option>
            <option value="reviewer">Reviewer: decide cases</option>
            <option value="admin">Admin: decide cases and change settings</option>
          </select>
        </label>}
        <button className="primary" disabled={busy || !name.trim()}>{busy ? 'Signing in…' : 'Sign in'}</button>
        {error && <p role="alert" className="error">{error}</p>}
      </form>
    </main>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const [auth, setAuth] = useState<'loading' | 'out' | 'expired' | 'in'>('loading');
  const [me, setMe] = useState<Me | null>(null);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [error, setError] = useState('');
  const help = useRef<HTMLDialogElement>(null);
  const path = usePathname();
  const router = useRouter();

  useEffect(() => {
    setAuth(getToken() ? 'in' : 'out');
    return onAuthChange((reason) => {
      setMe(null);
      setSettings(null);
      setError('');
      setAuth(reason === 'signed_in' ? 'in' : reason === 'expired' ? 'expired' : 'out');
    });
  }, []);

  const refreshSettings = useCallback(async () => { setSettings(await api<Settings>('/v1/settings')); }, []);
  const load = useCallback(async () => {
    setError('');
    try {
      const [who] = await Promise.all([api<Me>('/v1/me'), refreshSettings()]);
      setMe(who);
    } catch (err) { setError((err as Error).message); }
  }, [refreshSettings]);

  useEffect(() => {
    if (auth !== 'in') return;
    void load();
    // Keeps the kill switch current on every screen.
    const timer = setInterval(() => void refreshSettings().catch(() => {}), 5000);
    return () => clearInterval(timer);
  }, [auth, load, refreshSettings]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if ((e.target as HTMLElement).closest('input, textarea, select, dialog')) return;
      if (e.key === '?') help.current?.showModal();
      if (e.key === 'u') router.push('/');
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [router]);

  if (auth === 'loading') return <Loading />;
  if (auth !== 'in') return <SignIn expired={auth === 'expired'} />;
  if (!me || !settings) {
    return <main>{error ? <ErrorBox message={error} retry={load} /> : <Loading />}</main>;
  }
  return (
    <SessionContext.Provider value={{ me, settings, setSettings, refreshSettings }}>
      <a className="skip" href="#main">Skip to content</a>
      <header>
        <nav aria-label="Main">
          {NAV.map(([href, label]) => (
            <Link key={href} href={href} aria-current={path === href ? 'page' : undefined}>{label}</Link>
          ))}
        </nav>
        <div className="who">
          <span>{me.name} · {me.role}</span>
          <button onClick={() => help.current?.showModal()} aria-label="Keyboard shortcuts">?</button>
          <button onClick={signOut}>Sign out</button>
        </div>
      </header>
      {settings.kill_switch && (
        <p className="killbar" role="status">Kill switch is on. Every case waits for a person and no refund is sent.</p>
      )}
      <main id="main">{children}</main>
      <dialog ref={help} aria-labelledby="keys">
        <h2 id="keys">Keyboard shortcuts</h2>
        <dl className="facts">
          <dt><kbd>j</kbd> / <kbd>k</kbd></dt><dd>Next or previous case in the queue</dd>
          <dt><kbd>Enter</kbd></dt><dd>Open the selected case</dd>
          <dt><kbd>u</kbd></dt><dd>Back to the queue</dd>
          <dt><kbd>Tab</kbd></dt><dd>Move between controls</dd>
          <dt><kbd>?</kbd></dt><dd>Show this list</dd>
          <dt><kbd>Esc</kbd></dt><dd>Close</dd>
        </dl>
        <form method="dialog"><button>Close</button></form>
      </dialog>
    </SessionContext.Provider>
  );
}
