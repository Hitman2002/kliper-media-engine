/** Connection choice. The token lives in sessionStorage only, so closing the tab drops it. */
export type Session = { mode: 'demo' } | { mode: 'api'; token: string };

const KEY = 'kliper.session';

export function loadSession(): Session | null {
  try {
    const value = JSON.parse(sessionStorage.getItem(KEY) ?? 'null') as Session | null;
    if (value?.mode === 'demo') return value;
    return value?.mode === 'api' && value.token ? value : null;
  } catch {
    return null;
  }
}

export function saveSession(session: Session | null): void {
  if (session) sessionStorage.setItem(KEY, JSON.stringify(session));
  else sessionStorage.removeItem(KEY);
}
