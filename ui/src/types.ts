export interface BotVote {
  id: string;
  name: string;
  style: string;
  direction: 'UP' | 'DOWN' | 'NEUTRAL';
  confidence: number;
  metric: string;
  reason: string;
  weight: number;
}

export interface BotCouncil {
  tf: string;
  adx14: number;
  regime: string;
  regime_label: string;
  consensus_direction: 'UP' | 'DOWN' | 'NEUTRAL';
  consensus_label: string;
  consensus_strength: string;
  up_votes: number;
  down_votes: number;
  neutral_votes: number;
  bots: BotVote[];
}

export interface FuturesSimAsset {
  ok: boolean;
  symbol: string;
  timeframe: string;
  price: number;
  open_5m: number;
  delta_pct: number;
  ema5: number;
  ema13: number;
  ema21_4h: number;
  ema50_4h: number;
  htf_dir: string;
  rsi14: number;
  adx14: number;
  regime: string;
  taker_buy_pct: number;
  trend_dir: string;
  rev_dir: string;
  cvd_dir: string;
  signal_side?: 'LONG' | 'SHORT' | null;
  signal_reason?: string;
  council?: BotCouncil;
}

export interface FuturesSimTrade {
  id: number;
  symbol: string;
  side: 'LONG' | 'SHORT';
  leverage: number;
  margin_usd: number;
  notional_usd: number;
  qty: number;
  entry_price: number;
  mark_price?: number;
  best_price: number;
  sl_price: number;
  tp_price: number;
  trailing_active: number;
  opened_ts: number;
  closed_ts?: number | null;
  exit_price?: number | null;
  fee_usd: number;
  pnl_usd: number;
  unrealized_pnl?: number;
  unrealized_pnl_pct?: number;
  status: 'OPEN' | 'WIN' | 'LOSS' | 'DRAW';
  reason?: string;
  close_reason?: string;
}

export interface AutopilotStatus {
  enabled: boolean;
  version?: string;
  tier?: number;
  tier_label?: string;
  peak_equity_usd?: number;
  drawdown_pct?: number;
  margin_pct?: number;
  max_open_trades?: number;
  max_same_dir?: number;
  fog_radar_active?: boolean;
  dynamic_margin_usd: number;
  paused_long_min: number;
  paused_short_min: number;
}

export interface FuturesConfig {
  target_equity_usd?: number;
  max_loss_pct?: number;
  margin_per_trade: number;
  leverage: number;
  timeframe?: '1h' | '2h' | '3h' | '4h';
  sl_pct: number;
  tp_pct: number;
  trail_activate_pct: number;
  trail_callback_pct: number;
  btc_enabled: number;
  eth_enabled: number;
  bnb_enabled: number;
  sol_enabled?: number;
  xrp_enabled?: number;
  doge_enabled?: number;
  ada_enabled?: number;
  near_enabled?: number;
  sui_enabled?: number;
  link_enabled?: number;
  avax_enabled?: number;
  uni_enabled?: number;
  ltc_enabled?: number;
  dot_enabled?: number;
  atom_enabled?: number;
  etc_enabled?: number;
  fil_enabled?: number;
  algo_enabled?: number;
  aave_enabled?: number;
  bch_enabled?: number;
  trx_enabled?: number;
  autopilot_enabled?: number;
  [key: string]: number | string | undefined;
}

export interface FuturesSimState {
  paper_only: boolean;
  live_locked: boolean;
  running: boolean;
  initial_balance: number;
  balance: number;
  locked_margin: number;
  unrealized_pnl: number;
  equity: number;
  realized_pnl: number;
  roi_pct: number;
  target_equity_usd: number;
  max_loss_pct: number;
  floor_equity_usd: number;
  stop_reason?: string | null;
  wins: number;
  losses: number;
  win_rate_pct: number | null;
  config: FuturesConfig;
  autopilot_status?: AutopilotStatus;
  assets: FuturesSimAsset[];
  open_trades: FuturesSimTrade[];
  history: FuturesSimTrade[];
}

export interface FuturesLiveState {
  configured: boolean;
  api_key_masked: string;
  connected: boolean;
  can_trade_futures: boolean;
  enable_futures_api: boolean;
  ip_restricted: boolean;
  auto_enabled: boolean;
  last_error?: string | null;
  stop_reason?: string | null;
  last_sync_ts: number;
  wallet_balance: number | null;
  available_balance: number | null;
  unrealized_pnl: number;
  equity: number | null;
  open_positions: Array<{
    symbol: string;
    side: 'LONG' | 'SHORT';
    qty: number;
    entry_price: number;
    leverage: number;
    margin_usd: number;
    notional_usd: number;
    unrealized_pnl: number;
    unrealized_pnl_pct: number;
  }>;
  open_algo_orders: Array<{
    symbol: string;
    type: string;
    side: string;
    stopPrice: string;
    orderId: number;
  }>;
  symbol_limits: Record<string, { status: string; min_notional: number; step_size: number; min_qty: number; tick_size: number }>;
  config?: FuturesConfig;
  autopilot_status?: AutopilotStatus;
  orders: Array<{
    id: number;
    ts: number;
    symbol: string;
    side: string;
    qty: number;
    entry_price: number | null;
    order_id: string | null;
    status: string;
    reason: string;
    error: string | null;
  }>;
}

export interface State {
  now: number;
  version?: string;
  bot_running: boolean;
  bot_mode: string;
  btc_price?: number | null;
  btc_delta_pct?: number | null;
  futures_sim?: FuturesSimState | null;
  futures_live?: FuturesLiveState | null;
}
