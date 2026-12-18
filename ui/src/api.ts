import type { LocalLLMResult, SimState, State } from './types';

export async function fetchState(): Promise<State> {
  const r = await fetch('/api/state', { cache: 'no-store' });
  if (!r.ok) throw new Error(`/api/state ${r.status}`);
  return r.json();
}

export async function retrainLocalMl(): Promise<{ ok: boolean }> {
  const r = await fetch('/api/assistant/retrain', { method: 'POST' });
  if (!r.ok) throw new Error(`/api/assistant/retrain ${r.status}`);
  return r.json();
}

export async function askLocalLlm(tf: '1m' | '5m', model?: string): Promise<LocalLLMResult> {
  const r = await fetch('/api/assistant/llm', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ tf, model }),
  });
  if (!r.ok) throw new Error(`/api/assistant/llm ${r.status}`);
  return r.json();
}

export async function placeSimBet(params: {
  side: 'UP' | 'DOWN';
  stake: number;
  payout_rate: number | 'dynamic';
  dynamic_odds?: boolean;
  mode: 'window' | '5m';
  entry_price?: number;
}): Promise<{ ok: boolean; error?: string; state?: SimState }> {
  const r = await fetch('/api/sim/bet', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(params),
  });
  if (!r.ok) throw new Error(`/api/sim/bet ${r.status}`);
  return r.json();
}

export async function resetSim(
  initial_balance: number = 10,
  auto_stake?: number,
): Promise<{ ok: boolean; state?: SimState }> {
  const r = await fetch('/api/sim/reset', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ initial_balance, auto_stake }),
  });
  if (!r.ok) throw new Error(`/api/sim/reset ${r.status}`);
  return r.json();
}

export async function setSimStrategyMode(
  mode: 'v3' | 'sniper30s',
): Promise<{ ok: boolean; strategy_mode?: string; state?: SimState }> {
  const r = await fetch('/api/sim/mode', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ mode }),
  });
  if (!r.ok) throw new Error(`/api/sim/mode ${r.status}`);
  return r.json();
}

export async function saveBinanceKeys(api_key: string, api_secret: string): Promise<{ ok: boolean; error?: string }> {
  const r = await fetch('/api/binance/keys', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ api_key, api_secret }),
  });
  return r.json();
}

export async function updateBinanceConfig(cfg: Record<string, unknown>): Promise<{ ok: boolean; error?: string }> {
  const r = await fetch('/api/binance/config', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(cfg),
  });
  return r.json();
}

export async function toggleBinanceAuto(enabled: boolean): Promise<{ ok: boolean; error?: string }> {
  const r = await fetch('/api/binance/toggle', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled }),
  });
  return r.json();
}

export async function syncBinanceAccount(): Promise<{ ok: boolean }> {
  const r = await fetch('/api/binance/sync', { method: 'POST' });
  return r.json();
}

export async function emergencyStopBinance(): Promise<{ ok: boolean }> {
  const r = await fetch('/api/binance/emergency_stop', { method: 'POST' });
  return r.json();
}

export async function dismissBinanceCooldown(): Promise<{ ok: boolean }> {
  const r = await fetch('/api/binance/dismiss_cooldown', { method: 'POST' });
  return r.json();
}

export async function updateFuturesSimConfig(cfg: Record<string, unknown>): Promise<{ ok: boolean; error?: string }> {
  const r = await fetch('/api/futures_sim/config', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(cfg),
  });
  return r.json();
}

export async function toggleFuturesSim(running: boolean): Promise<{ ok: boolean; error?: string }> {
  const r = await fetch('/api/futures_sim/toggle', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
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
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ initial_balance, target_equity_usd, max_loss_pct }),
  });
  return r.json();
}

export async function closeFuturesSimTrade(trade_id?: number): Promise<{ ok: boolean }> {
  const r = await fetch('/api/futures_sim/close', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ trade_id }),
  });
  return r.json();
}

export async function updateFuturesLiveConfig(cfg: Record<string, unknown>): Promise<{ ok: boolean; error?: string }> {
  const r = await fetch('/api/futures_live/config', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(cfg),
  });
  return r.json();
}

export async function syncFuturesLive(): Promise<{ ok: boolean }> {
  const r = await fetch('/api/futures_live/sync', { method: 'POST' });
  return r.json();
}

export async function toggleFuturesLive(enabled: boolean): Promise<{ ok: boolean; error?: string }> {
  const r = await fetch('/api/futures_live/toggle', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ enabled }),
  });
  return r.json();
}

export async function closeFuturesLivePosition(symbol?: string): Promise<{ ok: boolean }> {
  const r = await fetch('/api/futures_live/close', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ symbol }),
  });
  return r.json();
}

export async function emergencyStopFuturesLive(): Promise<{ ok: boolean }> {
  const r = await fetch('/api/futures_live/emergency_stop', { method: 'POST' });
  return r.json();
}
