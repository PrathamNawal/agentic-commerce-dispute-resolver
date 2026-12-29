import { expireSession, getToken } from './auth';
import { API_URL } from './config';
import type { CaseEvent } from './types';

export class ApiError extends Error {
  constructor(readonly status: number, message: string) { super(message); }
}

async function send(path: string, init: RequestInit = {}): Promise<Response> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      ...init, cache: 'no-store',
      headers: { authorization: `Bearer ${getToken()}`, ...(init.body ? { 'content-type': 'application/json' } : {}) },
    });
  } catch (error) {
    if (init.signal?.aborted) throw error;
    throw new ApiError(0, "Can't reach the service. Check that it is running, then try again.");
  }
  if (res.ok) return res;
  if (res.status === 401) expireSession();
  const body = (await res.json().catch(() => null)) as { error?: { message?: string } } | null;
  throw new ApiError(res.status, body?.error?.message ?? `The service returned an error (${res.status}).`);
}

export async function api<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  return (await send(path, { method, body: body === undefined ? undefined : JSON.stringify(body) })).json() as Promise<T>;
}

/** Server-sent events over fetch, so the token travels in a header. Reconnects from the last seq seen. */
export function watchEvents(caseId: string, onEvent: (e: CaseEvent) => void, onLive: (live: boolean) => void): () => void {
  const abort = new AbortController();
  let after = 0;
  let closed = false;
  void (async () => {
    let wait = 500;
    while (!abort.signal.aborted) {
      try {
        const res = await send(`/v1/cases/${encodeURIComponent(caseId)}/events?after=${after}`, { signal: abort.signal });
        const reader = res.body!.pipeThrough(new TextDecoderStream()).getReader();
        onLive(true);
        wait = 500;
        let buffer = '';
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += value.replace(/\r/g, '');
          const blocks = buffer.split('\n\n');
          buffer = blocks.pop()!;
          for (const block of blocks) {
            const data = block.split('\n').filter((l) => l.startsWith('data:')).map((l) => l.slice(5).trim()).join('\n');
            if (!data) continue;
            const event = JSON.parse(data) as CaseEvent;
            after = Math.max(after, event.seq);
            onEvent(event);
            closed ||= event.type === 'closed';
          }
        }
      } catch (error) {
        if (error instanceof ApiError && [401, 403, 404].includes(error.status)) return;
      }
      if (abort.signal.aborted) return;
      onLive(false);
      if (closed) return;
      await new Promise((r) => setTimeout(r, wait));
      wait = Math.min(wait * 2, 8000);
    }
  })();
  return () => abort.abort();
}
