import type { State } from './types';

function authHeaders(): Record<string, string> {
  const h: Record<string, string> = { 'Content-Type': 'application/json' };
  try {
    const tok = localStorage.getItem('aura_api_token');
    if (tok) h['Authorization'] = `Bearer ${tok}`;
  } catch {
    // ignore storage errors
  }
  return h;
}

export async function fetchState(): Promise<State> {
  const r = await fetch('/api/state', { cache: 'no-store' });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

export async function updateFuturesSimConfig(cfg: Record<string, unknown>): Promise<{ ok: boolean; error?: string }> {
  const r = await fetch('/api/futures_sim/config', {
    method: 'POST',
    headers: authHeaders(),
    body: JSON.stringify(cfg),
  });
  return r.json();
}

export async function toggleFuturesSim(running: boolean): Promise<{ ok: boolean; error?: string }> {
  const r = await fetch('/api/futures_sim/toggle', {
    method: 'POST',
    headers: authHeaders(),
    body: JSON.stringify({ running }),
  });
  return r.json();
}

export async function resetFuturesSim(
  initial_balance: number,
  target_equity_usd?: number,
  max_loss_pct?: number,
): Promise<{ ok: boolean; error?: string }> {
  const r = await fetch('/api/futures_sim/reset', {
    method: 'POST',
    headers: authHeaders(),
    body: JSON.stringify({ initial_balance, target_equity_usd, max_loss_pct }),
  });
  return r.json();
}

export async function closeFuturesSimTrade(trade_id?: number): Promise<{ ok: boolean }> {
  const r = await fetch('/api/futures_sim/close', {
    method: 'POST',
    headers: authHeaders(),
    body: JSON.stringify({ trade_id }),
  });
  return r.json();
}

export async function updateFuturesLiveConfig(cfg: Record<string, unknown>): Promise<{ ok: boolean; error?: string }> {
  const r = await fetch('/api/futures_live/config', {
    method: 'POST',
    headers: authHeaders(),
    body: JSON.stringify(cfg),
  });
  return r.json();
}

export async function syncFuturesLive(): Promise<{ ok: boolean }> {
  const r = await fetch('/api/futures_live/sync', { method: 'POST', headers: authHeaders() });
  return r.json();
}

export async function toggleFuturesLive(enabled: boolean): Promise<{ ok: boolean; error?: string }> {
  const r = await fetch('/api/futures_live/toggle', {
    method: 'POST',
    headers: authHeaders(),
    body: JSON.stringify({ enabled }),
  });
  return r.json();
}

export async function closeFuturesLivePosition(symbol?: string): Promise<{ ok: boolean }> {
  const r = await fetch('/api/futures_live/close', {
    method: 'POST',
    headers: authHeaders(),
    body: JSON.stringify({ symbol }),
  });
  return r.json();
}

export async function emergencyStopFuturesLive(): Promise<{ ok: boolean }> {
  const r = await fetch('/api/futures_live/emergency_stop', { method: 'POST', headers: authHeaders() });
  return r.json();
}
