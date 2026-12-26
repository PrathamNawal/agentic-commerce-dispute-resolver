// The only file that knows how sign-in works. To move to Supabase Auth, replace signIn, signOut and getToken here.
import { API_URL } from './config';

const KEY = 'console.token';
type Listener = (reason: 'signed_in' | 'signed_out' | 'expired') => void;
const listeners = new Set<Listener>();
const emit: Listener = (reason) => listeners.forEach((l) => l(reason));

export const getToken = (): string | null => sessionStorage.getItem(KEY);

export function onAuthChange(listener: Listener): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export const USES_CODES = process.env.NEXT_PUBLIC_SIGN_IN === 'code';

/** `secret` is the person's sign-in code, or the role they picked on the demo sign-in. */
export async function signIn(name: string, secret: string): Promise<void> {
  const res = await fetch(`${API_URL}/auth/${USES_CODES ? 'login' : 'dev-login'}`, {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify(USES_CODES ? { username: name, code: secret } : { name, role: secret }),
  }).catch(() => { throw new Error("Can't reach the service. Check that it is running."); });
  if (res.status === 404) throw new Error('Demo sign-in is turned off on this service.');
  if (res.status === 401) throw new Error('That name and code do not match.');
  if (!res.ok) throw new Error('Sign-in failed. Check the name and try again.');
  sessionStorage.setItem(KEY, ((await res.json()) as { token: string }).token);
  emit('signed_in');
}

export function signOut(): void { sessionStorage.removeItem(KEY); emit('signed_out'); }

/** Called when the service rejects the token. */
export function expireSession(): void {
  if (!getToken()) return;
  sessionStorage.removeItem(KEY);
  emit('expired');
}
