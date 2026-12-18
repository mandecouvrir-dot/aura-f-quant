export interface Wallet {
  eoa: string;
  deposit: string;
  balance_pusd: number | null;
  value_usd: number | null;
}

export interface Market {
  condition_id: string;
  market_slug: string;
  up_token: string;
  down_token: string;
  start_ts: number;
  end_ts: number;
  tick_size: number;
  neg_risk: boolean;
  t_remaining: number;
}

export interface Book {
  best_bid: number | null;
  bid_size: number;
  best_ask: number | null;
  ask_size: number;
}

export interface Position {
  conditionId: string;
  title?: string;
  outcome?: string;
  size?: number;
  curPrice?: number;
  realizedPnl?: number;
  redeemable?: boolean;
  [k: string]: unknown;
}

export interface Decision {
  id: number;
  ts: number;
  market_slug: string;
  side: string | null;
  t_remaining: number;
  ask_price: number | null;
  ask_size: number | null;
  action: string;
  reason: string;
  dry_run: number;
}

export interface Order {
  id: number;
  ts: number;
  market_slug: string;
  condition_id: string;
  token_id: string;
  side: string;
  size: number;
  price: number;
  order_id: string | null;
  status: string;
  filled_size: number;
  error: string | null;
  dry_run: number;
}

export interface PnL {
  realized_usd: number;
  wins: number;
  losses: number;
  pending: number;
}

export interface Config {
  max_entry_price: number;
  loser_floor: number;
  seconds_before_close: number;
  min_t_remaining_sec: number;
  order_size_shares: number;
  max_open_positions: number;
  max_daily_loss_usd: number;
}

export interface Candle {
  t: number;
  o: number;
  h: number;
  l: number;
  c: number;
  v: number;
}

export interface AssistantFactor {
  label: string;
  value: string;
  bias: 'UP' | 'DOWN' | 'NEUTRAL';
  detail: string;
}

export interface BotWinRate {
  wins: number;
  losses: number;
  pending: number;
  win_rate_pct: number | null;
}

export interface MarketIntel {
  ok: boolean;
  funding_rate_pct: number | null;
  oi_delta_pct: number | null;
  futures_taker_ratio: number | null;
  ls_ratio: number | null;
  btc_15m_trend: 'UP' | 'DOWN' | 'NEUTRAL';
  btc_15m_delta_pct: number | null;
  eth_5m_delta_pct: number | null;
  fear_greed_val: number | null;
  fear_greed_label: string | null;
  derivatives_bias: 'UP' | 'DOWN' | 'NEUTRAL';
  derivatives_note: string;
}

export interface HourlySlot {
  hour: number;
  label: string;
  wins: number;
  losses: number;
  total: number;
  win_rate_pct: number;
  pnl: number;
}

export interface HourlyStats {
  source: string;
  current_hour: number;
  current_hour_wr: number | null;
  best_hours: HourlySlot[];
  worst_hours: HourlySlot[];
  all_hours: HourlySlot[];
}

export interface CouncilBot {
  id: string;
  name: string;
  style: string;
  direction: 'UP' | 'DOWN' | 'NEUTRAL';
  confidence: number;
  metric: string;
  reason: string;
  weight?: number;
  winrate?: BotWinRate;
}

export interface BotCouncil {
  tf: string;
  adx14?: number;
  htf_dir?: string;
  regime?: 'TRENDING' | 'RANGING' | 'MIXED';
  regime_label?: string;
  consensus_direction: 'UP' | 'DOWN' | 'NEUTRAL';
  consensus_label: string;
  consensus_strength: string;
  up_votes: number;
  down_votes: number;
  neutral_votes: number;
  bots: CouncilBot[];
}

export interface AssistantProfile {
  timeframe: '1m' | '5m';
  ema5: number;
  ema13: number;
  rsi14: number;
  vwap: number;
  vwap_label?: string;
  atr_usd: number;
  atr_pct: number;
  last3_up: number;
  est_up_prob: number;
  est_down_prob: number;
  direction: 'UP' | 'DOWN' | 'NEUTRAL';
  signal: string;
  confidence: number;
  score: number;
  summary_vi: string;
  caution_vi: string;
  factors: AssistantFactor[];
  council?: BotCouncil;
}

export interface LocalMLPrediction {
  ready: boolean;
  model_name: string;
  trained_at: number;
  train_samples: number;
  train_cycles?: number;
  val_accuracy: number | null;
  is_training: boolean;
  last_error: string | null;
  prob_up: number;
  prob_down: number;
  direction: 'UP' | 'DOWN' | 'NEUTRAL';
  label: string;
}

export interface WinRateRecord {
  window_ts: number;
  created_ts: number;
  open_price: number;
  pred_direction: string;
  ml_prob_up: number | null;
  combined_score: number | null;
  confidence: number | null;
  actual_direction: string | null;
  close_price: number | null;
  is_win: number | null;
}

export interface WinRateStats {
  total: number;
  settled: number;
  wins: number;
  losses: number;
  pending: number;
  win_rate_pct: number | null;
  recent: WinRateRecord[];
}

export interface LocalLLMInfo {
  available: boolean;
  provider: string | null;
  host: string | null;
  models: string[];
  default_model: string | null;
  hint?: string;
}

export interface LocalLLMResult {
  ok: boolean;
  provider?: string;
  model?: string;
  tf?: string;
  text?: string;
  elapsed_sec?: number;
  error?: string;
  ts: number;
}

export interface AssistantAnalysis {
  ts: number;
  ok: boolean;
  source: string;
  error?: string;
  price?: number;
  open_5m?: number;
  high_5m?: number;
  low_5m?: number;
  delta_usd?: number;
  delta_pct?: number;
  ema5?: number;
  ema13?: number;
  rsi14?: number;
  vwap?: number;
  vwap_label?: string;
  atr_usd?: number;
  atr_pct?: number;
  obi?: number;
  last3_up?: number;
  est_up_prob?: number;
  est_down_prob?: number;
  direction: 'UP' | 'DOWN' | 'NEUTRAL';
  signal: string;
  confidence: number;
  score: number;
  summary_vi: string;
  caution_vi: string;
  factors: AssistantFactor[];
  local_t_remaining?: number;
  candles_1m?: Candle[];
  candles_5m?: Candle[];
  profiles?: Record<'1m' | '5m', AssistantProfile>;
  council?: BotCouncil;
  ml?: LocalMLPrediction;
  winrate?: WinRateStats;
  intel?: MarketIntel;
  hourly?: HourlyStats;
}

export interface EthAssistantAnalysis {
  ok: boolean;
  ts: number;
  symbol: string;
  error?: string;
  price?: number;
  open_5m?: number;
  delta_usd?: number;
  delta_pct?: number;
  ema5?: number;
  ema13?: number;
  rsi14?: number;
  adx14?: number;
  htf_dir?: string;
  regime?: 'TRENDING' | 'RANGING' | 'MIXED';
  taker_buy_pct?: number;
  direction?: 'UP' | 'DOWN' | 'NEUTRAL';
  signal?: string;
  confidence?: number;
  score?: number;
  est_up_prob?: number;
  summary_vi?: string;
  caution_vi?: string;
  council?: BotCouncil;
  factors?: AssistantFactor[];
  signal_side?: 'UP' | 'DOWN' | null;
  signal_reason?: string;
  wait_reason?: string;
  cur_win_ts?: number;
  t_rem?: number;
  candles_1m?: Candle[];
  candles_5m?: Candle[];
}

export interface AssistantHistoryItem {
  ts: number;
  price: number | null;
  delta_pct: number | null;
  direction: 'UP' | 'DOWN' | 'NEUTRAL';
  signal: string;
  confidence: number;
  score: number;
  rsi14: number | null;
  obi: number | null;
}

export interface SimSession {
  id: number;
  started_ts: number;
  ended_ts: number | null;
  start_balance: number;
  peak_balance: number;
  end_balance: number;
  stake_per_trade: number;
  status: string;
  trades: number;
  wins: number;
  losses: number;
  pnl: number;
  win_rate_pct: number | null;
}

export interface SimTrade {
  id: number;
  created_ts: number;
  settle_ts: number;
  side: 'UP' | 'DOWN';
  stake: number;
  payout_rate: number;
  entry_price: number;
  settle_price: number | null;
  status: 'OPEN' | 'WIN' | 'LOSS' | 'DRAW';
  pnl: number;
  session_id?: number | null;
  source?: string;
  reason?: string;
  balance_after?: number | null;
}

export interface SkipEvent {
  window_ts: number;
  ts: number;
  reason: string;
}

export interface SimState {
  auto_running?: boolean;
  auto_stake?: number;
  strategy_mode?: 'v3' | 'sniper30s';
  wait_reason?: string;
  skip_event?: SkipEvent | null;
  session?: SimSession | null;
  sessions?: SimSession[];
  balance: number;
  locked_stake: number;
  equity: number;
  initial_balance: number;
  realized_pnl: number;
  roi_pct: number;
  wins: number;
  losses: number;
  draws: number;
  win_rate_pct: number | null;
  default_payout_rate: number;
  min_stake: number;
  max_stake: number;
  open_trades: SimTrade[];
  history: SimTrade[];
}

export interface BinanceConfig {
  use_testnet: number;
  account_mode?: 'prediction' | 'futures_testnet' | 'futures_live';
  symbol: string;
  margin_usd: number;
  leverage: number;
  sl_pct: number;
  tp_pct: number;
  max_daily_loss_usd: number;
  daily_profit_target_usd: number;
  run_mode?: 'until_stop' | 'target';
  min_balance_floor_usd?: number;
  use_balance_floor?: number;
  early_tp_enabled?: number;
  early_tp_pct?: number;
  skip_london_session?: number;
  use_loss_cooldown?: number;
  max_consec_losses?: number;
  btc_enabled?: number;
  eth_enabled?: number;
  eth_margin_usd?: number;
}

export interface BinancePosition {
  symbol: string;
  side: 'LONG' | 'SHORT';
  qty: number;
  entry_price: number;
  mark_price: number;
  unrealized_pnl: number;
  leverage: number;
}

export interface BinanceOrderLog {
  id: number;
  ts: number;
  env: string;
  symbol: string;
  side: string;
  qty: number;
  entry_price: number | null;
  order_id: string | null;
  status: string;
  reason: string;
  error: string | null;
}

export interface BinancePredictionBalanceItem {
  accountType: string;
  availableBalanceDisplay: string;
  enabled: boolean;
}

export interface BinancePredictionMarket {
  slug: string;
  question: string;
  chainId: string;
  feeRateBps: number;
  slippageBps: number;
  up_price: number | null;
  up_token_id: string | null;
  down_price: number | null;
  down_token_id: string | null;
}

export interface BinanceState {
  configured: boolean;
  api_key_masked: string;
  connected: boolean;
  auto_enabled: boolean;
  london_paused?: boolean;
  real_cooldown_reason?: string | null;
  locked_reason: string | null;
  last_error: string | null;
  last_sync_ts: number;
  wallet_balance: number | null;
  available_balance: number | null;
  unrealized_pnl: number;
  daily_realized_pnl: number;
  open_position: BinancePosition | null;
  prediction_wallet?: { walletAddress: string; walletId: string; registeredTime?: number } | null;
  prediction_balances?: BinancePredictionBalanceItem[];
  prediction_portfolio?: {
    active_positions: number;
    total_current_value: number;
    total_realized_pnl: number;
    total_unrealized_pnl: number;
    total_pnl: number;
  } | null;
  prediction_market?: BinancePredictionMarket | null;
  active_prediction_pos?: {
    side: 'UP' | 'DOWN';
    stake_usd: number;
    shares: number;
    entry_price: number;
    current_value_usd: number;
    current_pnl_usd: number;
    window_ts: number;
  } | null;
  eth_prediction_market?: BinancePredictionMarket | null;
  eth_active_pos?: {
    side: 'UP' | 'DOWN';
    stake_usd: number;
    shares: number;
    entry_price: number;
    current_value_usd: number;
    current_pnl_usd: number;
    window_ts: number;
  } | null;
  config: BinanceConfig;
  orders: BinanceOrderLog[];
}

export interface FuturesSimAsset {
  ok: boolean;
  symbol: string;
  price?: number;
  open_5m?: number;
  delta_pct?: number;
  rsi14?: number;
  adx14?: number;
  htf_dir?: string;
  regime?: 'TRENDING' | 'RANGING' | 'MIXED';
  taker_buy_pct?: number;
  signal_side?: 'LONG' | 'SHORT' | null;
  signal_reason?: string;
  council?: BotCouncil;
}

export interface FuturesSimTrade {
  id: number;
  symbol: string;
  side: 'LONG' | 'SHORT';
  margin_usd: number;
  leverage: number;
  notional_usd: number;
  qty: number;
  entry_price: number;
  mark_price?: number;
  sl_price: number;
  tp_price: number;
  best_price: number;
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
  config: {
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
  };
  autopilot_status?: {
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
  };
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
  config?: {
    target_equity_usd: number;
    max_loss_pct: number;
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
  };
  autopilot_status?: {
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
  };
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
  assistant_only?: boolean;
  bot_running: boolean;
  bot_mode: string;       // 'assistant' | 'paper' | 'live' | 'stopped' | 'unknown'
  risk_state: string;
  wallet: Wallet;
  market: Market | null;
  book_up: Book | null;
  book_down: Book | null;
  assistant: AssistantAnalysis | null;
  eth_assistant?: EthAssistantAnalysis | null;
  assistant_history: AssistantHistoryItem[];
  local_llm?: LocalLLMInfo | null;
  llm_result?: LocalLLMResult | null;
  sim?: SimState | null;
  futures_sim?: FuturesSimState | null;
  futures_live?: FuturesLiveState | null;
  binance?: BinanceState | null;
  positions: Position[];
  pnl: PnL;
  config: Config;
  decisions: Decision[];
  orders: Order[];
  errors: Record<string, string>;
}
