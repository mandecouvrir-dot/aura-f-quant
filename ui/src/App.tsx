import { useEffect, useRef, useState } from 'react';
import type { CSSProperties, ReactNode } from 'react';
import {
  askLocalLlm,
  closeFuturesLivePosition,
  closeFuturesSimTrade,
  dismissBinanceCooldown,
  emergencyStopBinance,
  emergencyStopFuturesLive,
  fetchState,
  placeSimBet,
  resetFuturesSim,
  resetSim,
  retrainLocalMl,
  saveBinanceKeys,
  setSimStrategyMode,
  syncBinanceAccount,
  syncFuturesLive,
  toggleBinanceAuto,
  toggleFuturesLive,
  toggleFuturesSim,
  updateBinanceConfig,
  updateFuturesLiveConfig,
  updateFuturesSimConfig,
} from './api';
import type {
  AssistantAnalysis,
  AssistantFactor,
  BinanceState,
  Book,
  BotCouncil,
  Candle,
  EthAssistantAnalysis,
  FuturesLiveState,
  FuturesSimState,
  HourlyStats,
  LocalLLMInfo,
  LocalLLMResult,
  LocalMLPrediction,
  MarketIntel,
  SimState,
  State,
  WinRateStats,
} from './types';
import { fmtDur, fmtNum, fmtPx, fmtTime } from './format';
import { LANG_OPTIONS, loadSavedLang, saveLang, tr } from './i18n';
import type { Lang } from './i18n';

const POLL_MS = 2000;

function playChime(kind: 'UP' | 'DOWN' | 'WIN' | 'LOSS' | 'SKIP') {
  try {
    const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const notes =
      kind === 'UP'
        ? [660, 880, 1100]
        : kind === 'DOWN'
          ? [780, 580, 440]
          : kind === 'WIN'
            ? [880, 1175]
            : kind === 'SKIP'
              ? [520, 520]
              : [390, 310];
    notes.forEach((freq, idx) => {
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = 'sine';
      osc.frequency.value = freq;
      const t0 = ctx.currentTime + idx * 0.11;
      gain.gain.setValueAtTime(0.001, t0);
      gain.gain.exponentialRampToValueAtTime(0.18, t0 + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.001, t0 + 0.16);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(t0);
      osc.stop(t0 + 0.17);
    });
    setTimeout(() => ctx.close(), 700);
  } catch {
    // ignore audio errors
  }
}

function showDesktopNotify(title: string, body: string) {
  try {
    if ('Notification' in window && Notification.permission === 'granted') {
      new Notification(title, { body, silent: false });
    }
  } catch {
    // ignore notification errors
  }
}

export default function App() {
  const [state, setState] = useState<State | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [now, setNow] = useState<number>(Date.now() / 1000);
  const [wsPrice, setWsPrice] = useState<number | null>(null);
  const [liveTicks, setLiveTicks] = useState<{ t: number; p: number }[]>([]);
  const [wsConnected, setWsConnected] = useState<boolean>(false);
  const [ethWsPrice, setEthWsPrice] = useState<number | null>(null);
  const [ethLiveTicks, setEthLiveTicks] = useState<{ t: number; p: number }[]>([]);
  const [tf, setTf] = useState<'1m' | '5m'>('5m');
  const [chartView, setChartView] = useState<'candles' | 'live' | 'tv'>('candles');
  const [workspace, setWorkspace] = useState<'prediction' | 'futures_paper' | 'futures_live'>('futures_paper');
  const [lang, setLang] = useState<Lang>(() => loadSavedLang());
  const handleChangeLang = (next: Lang) => {
    setLang(next);
    saveLang(next);
  };
  const [fullReport, setFullReport] = useState<boolean>(false);
  const [alertsOn, setAlertsOn] = useState<boolean>(() => {
    try {
      return localStorage.getItem('btc5m_alerts') !== '0';
    } catch {
      return true;
    }
  });
  const [toast, setToast] = useState<{ title: string; body: string; kind: 'UP' | 'DOWN' | 'WIN' | 'LOSS' | 'SKIP' } | null>(null);
  const lastWsPaint = useRef<number>(0);
  const lastEthWsPaint = useRef<number>(0);
  const lastOpenTradeId = useRef<number>(-1);
  const lastHistTradeId = useRef<number>(-1);
  const lastSkipWindowTs = useRef<number>(-1);

  const fireAlert = (kind: 'UP' | 'DOWN' | 'WIN' | 'LOSS' | 'SKIP', title: string, body: string) => {
    if (!alertsOn) return;
    playChime(kind);
    showDesktopNotify(title, body);
    setToast({ title, body, kind });
    setTimeout(() => {
      setToast((prev) => (prev && prev.title === title ? null : prev));
    }, 8000);
  };

  const handleToggleAlerts = async () => {
    if (!alertsOn) {
      if ('Notification' in window && Notification.permission === 'default') {
        try {
          await Notification.requestPermission();
        } catch {
          // ignore
        }
      }
      setAlertsOn(true);
      try { localStorage.setItem('btc5m_alerts', '1'); } catch {}
      playChime('UP');
      showDesktopNotify('🔔 Đã bật thông báo Bot BTC 5M', 'Mỗi khi Bot chọn TĂNG hoặc GIẢM sẽ nhảy thông báo kèm âm thanh.');
    } else {
      setAlertsOn(false);
      try { localStorage.setItem('btc5m_alerts', '0'); } catch {}
    }
  };

  const handleTestAlert = async () => {
    if ('Notification' in window && Notification.permission === 'default') {
      try {
        await Notification.requestPermission();
      } catch {
        // ignore
      }
    }
    const active = state?.sim?.open_trades?.[0];
    if (active) {
      const isUp = active.side === 'UP';
      fireAlert(
        active.side,
        `🤖 BOT ĐANG CHỌN: ${isUp ? '▲ TĂNG (UP)' : '▼ GIẢM (DOWN)'} · $${active.stake}`,
        `Vào @ $${active.entry_price.toFixed(1)} · ${active.reason || 'Auto-Sim'} · Win-Rate: ${state?.sim?.win_rate_pct ?? '—'}%`,
      );
    } else {
      fireAlert(
        'UP',
        '🤖 TEST THÔNG BÁO: ▲ BOT CHỌN TĂNG (UP)',
        'Thông báo & âm thanh trên laptop đã hoạt động bình thường!',
      );
    }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setFullReport(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  useEffect(() => {
    let cancelled = false;
    const tick = async () => {
      try {
        const s = await fetchState();
        if (cancelled) return;
        setState(s);
        setErr(null);
      } catch (e) {
        if (!cancelled) setErr(String(e));
      }
    };
    tick();
    const id = setInterval(tick, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, []);

  // Direct Binance WebSocket for instant sub-second BTC price & live candle updates
  useEffect(() => {
    let ws: WebSocket | null = null;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    let closed = false;

    const connect = () => {
      if (closed) return;
      try {
        ws = new WebSocket('wss://stream.binance.com:9443/ws/btcusdt@aggTrade');
        ws.onopen = () => {
          if (!closed) setWsConnected(true);
        };
        ws.onmessage = (ev) => {
          const ts = performance.now();
          if (ts - lastWsPaint.current < 250) return; // Smooth 4fps live chart motion & low CPU
          try {
            const msg = JSON.parse(ev.data);
            const p = parseFloat(msg.p);
            if (!Number.isNaN(p)) {
              lastWsPaint.current = ts;
              setWsPrice(p);
              const nowSec = Date.now() / 1000;
              setLiveTicks((prev) => {
                const next = prev.length >= 120 ? prev.slice(prev.length - 119) : prev.slice();
                next.push({ t: nowSec, p });
                return next;
              });
            }
          } catch {
            // ignore malformed tick
          }
        };
        ws.onclose = () => {
          if (!closed) {
            setWsConnected(false);
            retryTimer = setTimeout(connect, 2500);
          }
        };
        ws.onerror = () => {
          ws?.close();
        };
      } catch {
        if (!closed) retryTimer = setTimeout(connect, 3000);
      }
    };
    connect();
    return () => {
      closed = true;
      if (retryTimer) clearTimeout(retryTimer);
      ws?.close();
    };
  }, []);

  const btcEnabled = (state?.binance?.config?.btc_enabled ?? 1) === 1;
  const ethEnabled = (state?.binance?.config?.eth_enabled ?? 0) === 1;

  // Aura v5: Direct Binance WebSocket for ETH/USDT when ETH 5M checkbox is enabled
  useEffect(() => {
    if (!ethEnabled) {
      setEthWsPrice(null);
      setEthLiveTicks([]);
      return;
    }
    let ws: WebSocket | null = null;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    let closed = false;

    const connect = () => {
      if (closed) return;
      try {
        ws = new WebSocket('wss://stream.binance.com:9443/ws/ethusdt@aggTrade');
        ws.onmessage = (ev) => {
          const ts = performance.now();
          if (ts - lastEthWsPaint.current < 250) return;
          try {
            const msg = JSON.parse(ev.data);
            const p = parseFloat(msg.p);
            if (!Number.isNaN(p)) {
              lastEthWsPaint.current = ts;
              setEthWsPrice(p);
              const nowSec = Date.now() / 1000;
              setEthLiveTicks((prev) => {
                const next = prev.length >= 120 ? prev.slice(prev.length - 119) : prev.slice();
                next.push({ t: nowSec, p });
                return next;
              });
            }
          } catch {
            // ignore malformed tick
          }
        };
        ws.onclose = () => {
          if (!closed) retryTimer = setTimeout(connect, 2500);
        };
        ws.onerror = () => ws?.close();
      } catch {
        if (!closed) retryTimer = setTimeout(connect, 3000);
      }
    };
    connect();
    return () => {
      closed = true;
      if (retryTimer) clearTimeout(retryTimer);
      ws?.close();
    };
  }, [ethEnabled]);

  useEffect(() => {
    const sim = state?.sim;
    if (!sim) return;

    // Detect newly opened bot trade -> pop laptop notification + chime
    const topOpen = sim.open_trades?.[0];
    if (topOpen) {
      if (lastOpenTradeId.current < 0) {
        lastOpenTradeId.current = topOpen.id;
      } else if (topOpen.id > lastOpenTradeId.current) {
        lastOpenTradeId.current = topOpen.id;
        const isUp = topOpen.side === 'UP';
        fireAlert(
          topOpen.side,
          `🤖 BOT CHỌN: ${isUp ? '▲ TĂNG (UP)' : '▼ GIẢM (DOWN)'} · $${topOpen.stake}`,
          `Vào @ $${topOpen.entry_price.toFixed(1)} | ${topOpen.reason || 'Hội đồng 5 Bot'} | WR: ${sim.win_rate_pct ?? '—'}%`,
        );
      }
    }

    // Detect newly settled trade -> pop result notification
    const topHist = sim.history?.[0];
    if (topHist) {
      if (lastHistTradeId.current < 0) {
        lastHistTradeId.current = topHist.id;
      } else if (topHist.id > lastHistTradeId.current) {
        lastHistTradeId.current = topHist.id;
        const isWin = topHist.status === 'WIN';
        fireAlert(
          isWin ? 'WIN' : 'LOSS',
          isWin ? `✅ THẮNG +$${topHist.pnl.toFixed(0)}` : `❌ THUA -$${Math.abs(topHist.pnl).toFixed(0)}`,
          `Cửa ${topHist.side === 'UP' ? 'TĂNG' : 'GIẢM'} @ $${topHist.entry_price.toFixed(0)} → $${topHist.settle_price?.toFixed(0) ?? '—'} | Số dư: $${sim.balance.toFixed(0)}`,
        );
      }
    }
    // Detect when Aura formally SKIPS a 5m round -> pop "AURA KHÔNG CHỌN" notification
    const skipEv = sim.skip_event;
    if (skipEv && skipEv.window_ts) {
      if (lastSkipWindowTs.current < 0) {
        lastSkipWindowTs.current = skipEv.window_ts;
      } else if (skipEv.window_ts > lastSkipWindowTs.current) {
        lastSkipWindowTs.current = skipEv.window_ts;
        fireAlert(
          'SKIP',
          '⏭️ AURA KHÔNG CHỌN PHIÊN NÀY (BỎ QUA)',
          `${skipEv.reason} · Đứng ngoài bảo toàn vốn!`,
        );
      }
    }
  }, [state?.sim]);

  useEffect(() => {
    const id = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(id);
  }, []);

  const m = state?.market;
  const rawA = state?.assistant;
  const livePrice = wsPrice ?? rawA?.price ?? null;

  // Patch live WebSocket price onto the latest candle & 5m delta so the chart reacts in <100ms
  const patchCandles = (list?: Candle[]) => {
    if (!list || !list.length || livePrice == null) return list;
    const copy = list.slice();
    const last = { ...copy[copy.length - 1] };
    last.c = livePrice;
    if (livePrice > last.h) last.h = livePrice;
    if (livePrice < last.l) last.l = livePrice;
    copy[copy.length - 1] = last;
    return copy;
  };

  const activeProfile = rawA?.profiles?.[tf];

  const a: AssistantAnalysis | null = rawA
    ? {
        ...rawA,
        ...(activeProfile ?? {}),
        price: livePrice ?? rawA.price,
        delta_usd:
          livePrice != null && rawA.open_5m != null
            ? livePrice - rawA.open_5m
            : rawA.delta_usd,
        delta_pct:
          livePrice != null && rawA.open_5m != null && rawA.open_5m > 0
            ? ((livePrice - rawA.open_5m) / rawA.open_5m) * 100
            : rawA.delta_pct,
        candles_1m: patchCandles(rawA.candles_1m),
        candles_5m: patchCandles(rawA.candles_5m),
      }
    : null;

  const rawEth = state?.eth_assistant ?? null;
  const ethLivePrice = ethWsPrice ?? rawEth?.price ?? null;
  const patchEthCandles = (list?: Candle[]) => {
    if (!list || !list.length || ethLivePrice == null) return list;
    const copy = list.slice();
    const last = { ...copy[copy.length - 1] };
    last.c = ethLivePrice;
    if (ethLivePrice > last.h) last.h = ethLivePrice;
    if (ethLivePrice < last.l) last.l = ethLivePrice;
    copy[copy.length - 1] = last;
    return copy;
  };
  const ethA: EthAssistantAnalysis | null = rawEth
    ? {
        ...rawEth,
        price: ethLivePrice ?? rawEth.price,
        delta_usd:
          ethLivePrice != null && rawEth.open_5m != null
            ? ethLivePrice - rawEth.open_5m
            : rawEth.delta_usd,
        delta_pct:
          ethLivePrice != null && rawEth.open_5m != null && rawEth.open_5m > 0
            ? ((ethLivePrice - rawEth.open_5m) / rawEth.open_5m) * 100
            : rawEth.delta_pct,
        candles_1m: patchEthCandles(rawEth.candles_1m),
        candles_5m: patchEthCandles(rawEth.candles_5m),
      }
    : null;

  const tRem = m
    ? Math.max(0, m.end_ts - now)
    : Math.max(0, 300 - (now % 300));

  return (
    <div style={shellStyle}>
      <TopBar
        time={now}
        price={a?.price ?? null}
        deltaPct={a?.delta_pct ?? null}
        ethEnabled={ethEnabled}
        btcEnabled={btcEnabled}
        workspace={workspace}
        onChangeWorkspace={setWorkspace}
        lang={lang}
        onChangeLang={handleChangeLang}
        futuresSim={state?.futures_sim ?? null}
        futuresLive={state?.futures_live ?? null}
        source={wsConnected ? 'Binance WS · Realtime' : (a?.source ?? tr(lang, 'connecting'))}
        err={err}
        activeBotTrade={state?.sim?.open_trades?.[0] ?? null}
        simWinRate={state?.sim?.win_rate_pct ?? null}
        simWins={state?.sim?.wins ?? 0}
        simLosses={state?.sim?.losses ?? 0}
        alertsOn={alertsOn}
        onToggleAlerts={handleToggleAlerts}
        onTestAlert={handleTestAlert}
        onOpenFullReport={() => setFullReport(true)}
      />

      {toast && (
        <div
          className={
            toast.kind === 'UP' || toast.kind === 'WIN'
              ? 'bot-pick-up'
              : toast.kind === 'SKIP'
                ? 'bot-pick-wait'
                : 'bot-pick-down'
          }
          onClick={() => setToast(null)}
          style={{
            position: 'fixed',
            top: 38,
            right: 16,
            zIndex: 9998,
            minWidth: 320,
            maxWidth: 440,
            padding: '10px 14px',
            background: '#090c10',
            border: `2px solid ${
              toast.kind === 'UP' || toast.kind === 'WIN'
                ? 'var(--green)'
                : toast.kind === 'SKIP'
                  ? 'var(--amber)'
                  : 'var(--red)'
            }`,
            cursor: 'pointer',
          }}
        >
          <div
            style={{
              fontSize: 14,
              fontWeight: 800,
              color:
                toast.kind === 'UP' || toast.kind === 'WIN'
                  ? 'var(--green)'
                  : toast.kind === 'SKIP'
                    ? 'var(--amber-bright)'
                    : 'var(--red)',
            }}
          >
            {toast.title}
          </div>
          <div style={{ fontSize: 11.5, color: 'var(--txt-hi)', marginTop: 3 }}>{toast.body}</div>
        </div>
      )}

      {fullReport && (
        <FullReportModal
          analysis={a}
          tf={tf}
          onChangeTf={setTf}
          tRem={tRem}
          llmInfo={state?.local_llm ?? null}
          llmResult={state?.llm_result ?? null}
          sim={state?.sim ?? null}
          onClose={() => setFullReport(false)}
        />
      )}

      {workspace === 'futures_paper' || workspace === 'futures_live' ? (
        <FuturesWorkspace
          fs={state?.futures_sim ?? null}
          fl={state?.futures_live ?? null}
          mode={workspace === 'futures_live' ? 'live' : 'paper'}
          lang={lang}
          onChangeMode={(m) => setWorkspace(m === 'live' ? 'futures_live' : 'futures_paper')}
          onBackToPrediction={() => setWorkspace('prediction')}
        />
      ) : (
      <div className="main-grid">
        {/* LEFT COLUMN: BTC Live Metrics + Polymarket 5m Book + Safety Card */}
        <div style={colStack}>
          <Panel title="GIÁ BTC REALTIME · NẾN 5 PHÚT">
            <Row
              k="GIÁ HIỆN TẠI"
              v={a?.price != null ? `$${a.price.toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 })}` : '—'}
              hi
              big
              colored={a?.delta_usd ?? 0}
            />
            <Row
              k="MỞ CỬA NẾN 5M"
              v={a?.open_5m != null ? `$${a.open_5m.toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 })}` : '—'}
              mono
            />
            <Row
              k="BIẾN ĐỘNG 5M"
              v={
                a?.delta_usd != null && a?.delta_pct != null
                  ? `${a.delta_usd >= 0 ? '+' : ''}${a.delta_usd.toFixed(1)}$ (${a.delta_pct >= 0 ? '+' : ''}${a.delta_pct.toFixed(3)}%)`
                  : '—'
              }
              colored={a?.delta_usd ?? 0}
              mono
            />
            <Sep />
            <Row k="CAO / THẤP 5M" v={a?.high_5m && a?.low_5m ? `$${a.high_5m.toFixed(0)} / $${a.low_5m.toFixed(0)}` : '—'} mono />
            <Row k={`VWAP ${tf === '5m' ? '1 GIỜ' : '15 PHÚT'}`} v={a?.vwap != null ? `$${a.vwap.toFixed(1)}` : '—'} mono />
            <Row k={`RSI(14) ${tf.toUpperCase()}`} v={a?.rsi14 != null ? a.rsi14.toFixed(1) : '—'} mono />
            <Row
              k="SỔ LỆNH (OBI)"
              v={a?.obi != null ? `${a.obi >= 0 ? '+' : ''}${a.obi.toFixed(1)}%` : '—'}
              colored={a?.obi ?? 0}
              mono
            />
            <Row k={`BIÊN ĐỘ ATR(10) ${tf.toUpperCase()}`} v={a?.atr_usd != null ? `$${a.atr_usd.toFixed(1)}` : '—'} dim mono />
          </Panel>

          <Panel title={m ? `POLYMARKET 5M · ${m.market_slug.replace('btc-updown-5m-', '')}` : 'ĐẾM NGƯỢC CỬA SỔ 5 PHÚT'}>
            <Row
              k="THỜI GIAN CÒN LẠI"
              v={fmtDur(tRem)}
              hi
              big
              colored={tRem < 45 ? -1 : 1}
            />
            {m ? (
              <>
                <BookView label="UP  " book={state?.book_up} />
                <BookView label="DOWN" book={state?.book_down} />
              </>
            ) : (
              <div style={{ color: 'var(--txt-dim)', padding: '6px 0', fontSize: 11 }}>
                Đang đồng bộ kèo Polymarket 5m (dữ liệu giá BTC vẫn chạy realtime bình thường).
              </div>
            )}
          </Panel>

          <LocalMlPanel ml={a?.ml ?? null} />
          <MarketIntelPanel intel={a?.intel ?? null} />
          <HourlyStatsPanel hourly={a?.hourly ?? null} />
        </div>

        {/* CENTER COLUMN: Live Chart + $1,000 Simulator + Bottom Tabs (Sim History / Win-Rate / Ollama) */}
        <div style={colStack}>
          <ChartPanel
            analysis={a ?? null}
            ethAnalysis={ethA}
            btcEnabled={btcEnabled}
            ethEnabled={ethEnabled}
            btcStake={state?.binance?.config?.margin_usd ?? 1}
            ethStake={state?.binance?.config?.eth_margin_usd ?? 1}
            tf={tf}
            onChangeTf={(nextTf) => {
              setTf(nextTf);
              setChartView('candles');
            }}
            chartView={chartView}
            onSelectLive={() => setChartView('live')}
            onToggleTv={() => setChartView(chartView === 'tv' ? 'candles' : 'tv')}
            liveTicks={liveTicks}
            ethLiveTicks={ethLiveTicks}
          />

          {!state?.binance?.auto_enabled && (
            <SimulatorPanel
              sim={state?.sim ?? null}
              livePrice={a?.price ?? null}
              bookUp={state?.book_up ?? null}
              bookDown={state?.book_down ?? null}
              now={now}
            />
          )}

          <CenterBottomSecondaryTabs
            info={state?.local_llm ?? null}
            latestResult={state?.llm_result ?? null}
            tf={tf}
            sim={state?.sim ?? null}
            futuresSim={state?.futures_sim ?? null}
            winrate={a?.winrate ?? null}
            binance={state?.binance ?? null}
            onOpenFuturesWorkspace={() => setWorkspace('futures_paper')}
            onOpenFuturesLive={() => setWorkspace('futures_live')}
          />
        </div>

        {/* RIGHT COLUMN (WIDE): Dedicated Live Analysis + Bot Council (BTC + ETH) */}
        <div style={colStack}>
          <Panel
            title={
              btcEnabled && ethEnabled
                ? `TRỢ LÝ PHÂN TÍCH REALTIME · BTC & ETH (${tf.toUpperCase()})`
                : ethEnabled && !btcEnabled
                  ? `TRỢ LÝ PHÂN TÍCH REALTIME · ETH 5M`
                  : `TRỢ LÝ PHÂN TÍCH REALTIME · KHUNG ${tf.toUpperCase()} (${tf === '5m' ? 'XU HƯỚNG 5 PHÚT' : 'NHỊP NHANH 1 PHÚT'})`
            }
          >
            {(btcEnabled || !ethEnabled) && <AssistantBanner analysis={a ?? null} />}
            {ethEnabled && ethA && (
              <div style={btcEnabled ? { marginTop: 10, paddingTop: 10, borderTop: '1px dashed rgba(96,165,250,0.45)' } : undefined}>
                <div style={{ fontSize: 10, fontWeight: 800, color: '#60a5fa', letterSpacing: '0.8px', marginBottom: 4 }}>
                  Ξ NHẬN ĐỊNH ETH/USDT 5M · ${ethA.price?.toFixed(2) ?? '—'} ({(ethA.delta_pct ?? 0) >= 0 ? '+' : ''}{(ethA.delta_pct ?? 0).toFixed(3)}%)
                </div>
                <AssistantBanner
                  analysis={{
                    ts: ethA.ts,
                    ok: ethA.ok,
                    source: 'Binance ETH 5M',
                    price: ethA.price,
                    direction: ethA.direction ?? 'NEUTRAL',
                    signal: ethA.signal ?? 'ETH 5M · CHỜ TÍN HIỆU',
                    confidence: ethA.confidence ?? 50,
                    score: ethA.score ?? 0,
                    est_up_prob: ethA.est_up_prob ?? 0.5,
                    est_down_prob: 1 - (ethA.est_up_prob ?? 0.5),
                    summary_vi: ethA.summary_vi ?? ethA.wait_reason ?? 'Đang phân tích ETH 5M...',
                    caution_vi: ethA.caution_vi ?? 'Aura v5 ETH 5M áp dụng đầy đủ bộ lọc an toàn.',
                    factors: ethA.factors ?? [],
                  }}
                />
              </div>
            )}
          </Panel>

          <CenterBottomTabs
            council={a?.council ?? null}
            factors={a?.factors ?? []}
            ethCouncil={ethA?.council ?? null}
            ethFactors={ethA?.factors ?? []}
            btcEnabled={btcEnabled}
            ethEnabled={ethEnabled}
            tf={tf}
            onOpenFullReport={() => setFullReport(true)}
          />
        </div>
      </div>
      )}

      <BottomBar state={state} />
    </div>
  );
}

function calcEmaSeries(candles: Candle[], period: number): number[] {
  if (!candles.length) return [];
  const k = 2 / (period + 1);
  const out: number[] = [candles[0].c];
  for (let i = 1; i < candles.length; i++) {
    out.push(candles[i].c * k + out[i - 1] * (1 - k));
  }
  return out;
}

function ChartPanel({
  analysis,
  ethAnalysis,
  btcEnabled,
  ethEnabled,
  btcStake,
  ethStake,
  tf,
  onChangeTf,
  chartView,
  onSelectLive,
  onToggleTv,
  liveTicks,
  ethLiveTicks,
}: {
  analysis: AssistantAnalysis | null;
  ethAnalysis: EthAssistantAnalysis | null;
  btcEnabled: boolean;
  ethEnabled: boolean;
  btcStake: number;
  ethStake: number;
  tf: '1m' | '5m';
  onChangeTf: (tf: '1m' | '5m') => void;
  chartView: 'candles' | 'live' | 'tv';
  onSelectLive: () => void;
  onToggleTv: () => void;
  liveTicks: { t: number; p: number }[];
  ethLiveTicks: { t: number; p: number }[];
}) {
  const [localBtcOn, setLocalBtcOn] = useState(btcEnabled);
  const [localEthOn, setLocalEthOn] = useState(ethEnabled);
  const [localBtcStake, setLocalBtcStake] = useState(btcStake);
  const [localEthStake, setLocalEthStake] = useState(ethStake);

  useEffect(() => { setLocalBtcOn(btcEnabled); }, [btcEnabled]);
  useEffect(() => { setLocalEthOn(ethEnabled); }, [ethEnabled]);
  useEffect(() => { setLocalBtcStake(btcStake); }, [btcStake]);
  useEffect(() => { setLocalEthStake(ethStake); }, [ethStake]);

  const saveQuickPair = (patch: {
    btc_enabled?: boolean;
    eth_enabled?: boolean;
    margin_usd?: number;
    eth_margin_usd?: number;
  }) => {
    updateBinanceConfig({
      btc_enabled: patch.btc_enabled ?? localBtcOn,
      eth_enabled: patch.eth_enabled ?? localEthOn,
      margin_usd: patch.margin_usd ?? localBtcStake,
      eth_margin_usd: patch.eth_margin_usd ?? localEthStake,
    }).catch(() => {});
  };

  const showBtc = localBtcOn || !localEthOn;
  const showEth = localEthOn;
  const dualMode = showBtc && showEth;
  const chartHeight = dualMode ? 172 : 215;

  const btcCandles =
    tf === '5m'
      ? analysis?.candles_5m ?? []
      : analysis?.candles_1m ?? [];
  const ethCandles =
    tf === '5m'
      ? ethAnalysis?.candles_5m ?? []
      : ethAnalysis?.candles_1m ?? [];

  const assetTitle = dualMode
    ? 'BTC/USDT & ETH/USDT'
    : showEth
      ? 'ETH/USDT'
      : 'BTC/USDT';

  const tabBtn = (active: boolean, label: string, onClick: () => void) => (
    <button
      onClick={onClick}
      style={{
        background: active ? 'var(--amber)' : 'transparent',
        color: active ? '#000' : 'var(--txt-dim)',
        border: `1px solid ${active ? 'var(--amber)' : 'var(--border-hi)'}`,
        padding: '1px 7px',
        fontSize: 10,
        fontWeight: 700,
        cursor: 'pointer',
        fontFamily: 'inherit',
        letterSpacing: '0.6px',
      }}
    >
      {label}
    </button>
  );

  const renderChartBody = (
    sym: 'BTC' | 'ETH',
    candles: Candle[],
    ticks: { t: number; p: number }[],
    open5m?: number,
    price?: number,
  ) => {
    const decimals = sym === 'ETH' ? 2 : 1;
    if (chartView === 'tv') {
      return (
        <iframe
          key={`${sym}-${tf}`}
          title={`TradingView ${sym}USDT ${tf}`}
          src={`https://s.tradingview.com/widgetembed/?symbol=BINANCE%3A${sym}USDT&interval=${tf === '5m' ? '5' : '1'}&theme=dark&style=1&timezone=Asia%2FHo_Chi_Minh&hide_top_toolbar=0&hide_legend=0&save_image=0&allow_symbol_change=0`}
          style={{ width: '100%', height: dualMode ? 190 : 240, border: 'none', display: 'block' }}
        />
      );
    }
    if (chartView === 'live') {
      return (
        <LiveTickSvg
          ticks={ticks}
          open5m={open5m}
          price={price}
          height={chartHeight}
          decimals={decimals}
          symbolLabel={sym}
        />
      );
    }
    return (
      <CandlestickSvg
        candles={candles}
        open5m={open5m}
        price={price}
        height={chartHeight}
        decimals={decimals}
        symbolLabel={sym}
      />
    );
  };

  return (
    <div
      style={{
        border: '1px solid var(--border)',
        background: 'var(--bg-panel)',
        display: 'flex',
        flexDirection: 'column',
        minHeight: 0,
      }}
    >
      <div
        style={{
          ...panelTitleStyle,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
        }}
      >
        <span>
          {chartView === 'live'
            ? `BIỂU ĐỒ NHỊP LIVE ${assetTitle} (REALTIME 250MS)`
            : `BIỂU ĐỒ NẾN ${assetTitle} · KHUNG ${tf.toUpperCase()} (${tf === '5m' ? '30 NẾN 5 PHÚT' : '30 NẾN 1 PHÚT'})`}
        </span>
        <div style={{ display: 'flex', gap: 4 }}>
          {tabBtn(chartView === 'live', '⚡ NHỊP LIVE', onSelectLive)}
          {tabBtn(chartView === 'candles' && tf === '1m', 'KHUNG 1M', () => onChangeTf('1m'))}
          {tabBtn(chartView === 'candles' && tf === '5m', 'KHUNG 5M', () => onChangeTf('5m'))}
          {tabBtn(chartView === 'tv', 'TRADINGVIEW', onToggleTv)}
        </div>
      </div>

      {/* Aura v5 Quick Pair & Stake Selector Bar (Always visible right above charts) */}
      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          gap: 5,
          padding: '6px 8px',
          background: '#080b0f',
          borderBottom: '1px solid var(--border)',
        }}
      >
        {/* BTC 5M Row */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 5, flexWrap: 'wrap' }}>
          <label
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 5,
              cursor: 'pointer',
              minWidth: 82,
              fontWeight: 800,
              fontSize: 11,
              color: localBtcOn ? 'var(--amber-bright)' : 'var(--txt-dim)',
            }}
          >
            <input
              type="checkbox"
              checked={localBtcOn}
              onChange={(e) => {
                const v = e.target.checked;
                setLocalBtcOn(v);
                saveQuickPair({ btc_enabled: v });
              }}
              style={{ accentColor: 'var(--amber)', cursor: 'pointer', margin: 0, width: 14, height: 14 }}
            />
            ₿ BTC 5M
          </label>
          <span style={{ fontSize: 10, color: 'var(--txt-dim)' }}>Cược:</span>
          {[1, 2, 3, 5, 10].map((p) => (
            <button
              key={`top-btc-${p}`}
              disabled={!localBtcOn}
              onClick={() => {
                setLocalBtcStake(p);
                saveQuickPair({ margin_usd: p });
              }}
              style={{
                padding: '2px 8px',
                background: localBtcOn && localBtcStake === p ? 'var(--amber)' : 'transparent',
                color: localBtcOn && localBtcStake === p ? '#000' : 'var(--txt)',
                border: `1px solid ${localBtcOn && localBtcStake === p ? 'var(--amber)' : 'var(--border-hi)'}`,
                fontWeight: 800,
                fontSize: 10.5,
                cursor: localBtcOn ? 'pointer' : 'not-allowed',
                fontFamily: 'inherit',
                opacity: localBtcOn ? 1 : 0.45,
              }}
            >
              ${p}
            </button>
          ))}
          <input
            type="number"
            min={1}
            step={0.5}
            disabled={!localBtcOn}
            value={localBtcStake}
            onChange={(e) => {
              const v = Math.max(1, Number(e.target.value) || 1);
              setLocalBtcStake(v);
              saveQuickPair({ margin_usd: v });
            }}
            style={{
              width: 58,
              background: '#040507',
              color: 'var(--txt-hi)',
              border: '1px solid var(--border-hi)',
              padding: '2px 5px',
              fontSize: 11,
              fontWeight: 700,
              fontFamily: 'inherit',
              opacity: localBtcOn ? 1 : 0.45,
            }}
            title="Nhập mức cược BTC 5M (USD)"
          />
          <span style={{ fontSize: 10, color: 'var(--txt-dim)', marginLeft: 'auto' }}>
            {localBtcOn ? `Đang bật · $${localBtcStake}/lệnh` : 'Đang tắt'}
          </span>
        </div>

        {/* ETH 5M Row */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 5, flexWrap: 'wrap' }}>
          <label
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 5,
              cursor: 'pointer',
              minWidth: 82,
              fontWeight: 800,
              fontSize: 11,
              color: localEthOn ? '#60a5fa' : 'var(--txt-dim)',
            }}
          >
            <input
              type="checkbox"
              checked={localEthOn}
              onChange={(e) => {
                const v = e.target.checked;
                setLocalEthOn(v);
                saveQuickPair({ eth_enabled: v });
              }}
              style={{ accentColor: '#60a5fa', cursor: 'pointer', margin: 0, width: 14, height: 14 }}
            />
            Ξ ETH 5M
          </label>
          <span style={{ fontSize: 10, color: 'var(--txt-dim)' }}>Cược:</span>
          {[1, 2, 3, 5, 10].map((p) => (
            <button
              key={`top-eth-${p}`}
              disabled={!localEthOn}
              onClick={() => {
                setLocalEthStake(p);
                saveQuickPair({ eth_margin_usd: p });
              }}
              style={{
                padding: '2px 8px',
                background: localEthOn && localEthStake === p ? '#60a5fa' : 'transparent',
                color: localEthOn && localEthStake === p ? '#000' : 'var(--txt)',
                border: `1px solid ${localEthOn && localEthStake === p ? '#60a5fa' : 'var(--border-hi)'}`,
                fontWeight: 800,
                fontSize: 10.5,
                cursor: localEthOn ? 'pointer' : 'not-allowed',
                fontFamily: 'inherit',
                opacity: localEthOn ? 1 : 0.45,
              }}
            >
              ${p}
            </button>
          ))}
          <input
            type="number"
            min={1}
            step={0.5}
            disabled={!localEthOn}
            value={localEthStake}
            onChange={(e) => {
              const v = Math.max(1, Number(e.target.value) || 1);
              setLocalEthStake(v);
              saveQuickPair({ eth_margin_usd: v });
            }}
            style={{
              width: 58,
              background: '#040507',
              color: 'var(--txt-hi)',
              border: '1px solid var(--border-hi)',
              padding: '2px 5px',
              fontSize: 11,
              fontWeight: 700,
              fontFamily: 'inherit',
              opacity: localEthOn ? 1 : 0.45,
            }}
            title="Nhập mức cược ETH 5M (USD)"
          />
          <span style={{ fontSize: 10, color: localEthOn ? '#60a5fa' : 'var(--txt-dim)', marginLeft: 'auto' }}>
            {localEthOn ? `Đang bật · $${localEthStake}/lệnh` : 'Tích để bật biểu đồ & đánh ETH 5M'}
          </span>
        </div>
      </div>

      <div style={{ padding: chartView === 'tv' ? 0 : '6px 8px', display: 'flex', flexDirection: 'column', gap: dualMode ? 8 : 0 }}>
        {showBtc && (
          <div>
            {dualMode && (
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '2px 4px 4px', fontSize: 10.5 }}>
                <span style={{ color: 'var(--amber-bright)', fontWeight: 800 }}>₿ BTC/USDT 5M</span>
                <span style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                  <strong style={{ color: 'var(--txt-hi)' }}>${analysis?.price != null ? analysis.price.toFixed(1) : '—'}</strong>
                  <span style={{ color: (analysis?.delta_pct ?? 0) >= 0 ? 'var(--green)' : 'var(--red)', fontWeight: 700 }}>
                    {(analysis?.delta_pct ?? 0) >= 0 ? '+' : ''}{(analysis?.delta_pct ?? 0).toFixed(3)}%
                  </span>
                </span>
              </div>
            )}
            {renderChartBody('BTC', btcCandles, liveTicks, analysis?.open_5m, analysis?.price)}
          </div>
        )}

        {showEth && (
          <div style={dualMode ? { borderTop: '1px dashed var(--border-hi)', paddingTop: 6 } : undefined}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '2px 4px 4px', fontSize: 10.5, flexWrap: 'wrap', gap: 6 }}>
              <span style={{ color: '#60a5fa', fontWeight: 800 }}>
                Ξ ETH/USDT 5M {ethAnalysis?.regime ? `· ${ethAnalysis.regime} (ADX ${ethAnalysis.adx14 ?? '—'})` : ''}
              </span>
              <span style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                {ethAnalysis?.signal_side ? (
                  <span
                    style={{
                      padding: '1px 6px',
                      fontSize: 9.5,
                      fontWeight: 800,
                      background: ethAnalysis.signal_side === 'UP' ? 'rgba(0,255,127,0.16)' : 'rgba(255,48,48,0.16)',
                      color: ethAnalysis.signal_side === 'UP' ? 'var(--green)' : 'var(--red)',
                      border: `1px solid ${ethAnalysis.signal_side === 'UP' ? 'var(--green)' : 'var(--red)'}`,
                    }}
                  >
                    {ethAnalysis.signal_side === 'UP' ? '▲ TÍN HIỆU TĂNG' : '▼ TÍN HIỆU GIẢM'}
                  </span>
                ) : ethAnalysis?.wait_reason ? (
                  <span style={{ fontSize: 9.5, color: 'var(--txt-dim)' }}>{ethAnalysis.wait_reason}</span>
                ) : null}
                <strong style={{ color: 'var(--txt-hi)' }}>${ethAnalysis?.price != null ? ethAnalysis.price.toFixed(2) : '—'}</strong>
                <span style={{ color: (ethAnalysis?.delta_pct ?? 0) >= 0 ? 'var(--green)' : 'var(--red)', fontWeight: 700 }}>
                  {(ethAnalysis?.delta_pct ?? 0) >= 0 ? '+' : ''}{(ethAnalysis?.delta_pct ?? 0).toFixed(3)}%
                </span>
              </span>
            </div>
            {renderChartBody('ETH', ethCandles, ethLiveTicks, ethAnalysis?.open_5m, ethAnalysis?.price)}
          </div>
        )}
      </div>
    </div>
  );
}

function LiveTickSvg({
  ticks,
  open5m,
  price,
  height = 215,
  decimals = 1,
  symbolLabel = 'BTC',
}: {
  ticks: { t: number; p: number }[];
  open5m?: number;
  price?: number;
  height?: number;
  decimals?: number;
  symbolLabel?: string;
}) {
  const pts = ticks.length ? ticks : price != null ? [{ t: Date.now() / 1000, p: price }] : [];
  if (!pts.length) {
    return (
      <div style={{ height, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--txt-dim)' }}>
        Đang kết nối luồng giá {symbolLabel} realtime...<span className="caret">_</span>
      </div>
    );
  }

  const W = 720;
  const H = height;
  const padL = 8;
  const padR = 72;
  const padT = 14;
  const padB = 22;
  const chartW = W - padL - padR;
  const chartH = H - padT - padB;

  const prices = pts.map((x) => x.p);
  let minP = Math.min(...prices);
  let maxP = Math.max(...prices);
  if (open5m != null) {
    minP = Math.min(minP, open5m);
    maxP = Math.max(maxP, open5m);
  }
  const minSpan = symbolLabel === 'ETH' ? 0.8 : 12;
  const span = Math.max(maxP - minP, minSpan);
  minP -= span * 0.14;
  maxP += span * 0.14;

  const yPrice = (p: number) => padT + ((maxP - p) / (maxP - minP)) * chartH;
  const xAt = (i: number) =>
    pts.length <= 1 ? padL + chartW : padL + (i / (pts.length - 1)) * chartW;

  const lastP = pts[pts.length - 1].p;
  const isUp = open5m == null ? lastP >= pts[0].p : lastP >= open5m;
  const strokeCol = isUp ? '#00e676' : '#ff4d4d';
  const fillCol = isUp ? 'rgba(0, 230, 118, 0.14)' : 'rgba(255, 77, 77, 0.14)';

  const linePath = pts.map((pt, i) => `${i === 0 ? 'M' : 'L'} ${xAt(i).toFixed(1)} ${yPrice(pt.p).toFixed(1)}`).join(' ');
  const baseY = open5m != null ? yPrice(open5m) : padT + chartH;
  const areaPath =
    pts.length >= 2
      ? `${linePath} L ${xAt(pts.length - 1).toFixed(1)} ${baseY.toFixed(1)} L ${xAt(0).toFixed(1)} ${baseY.toFixed(1)} Z`
      : '';
  const gridLevels = [0, 0.25, 0.5, 0.75, 1].map((t) => maxP - t * (maxP - minP));

  return (
    <div style={{ width: '100%' }}>
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', height: H, display: 'block' }}>
        {gridLevels.map((lvl, i) => {
          const y = yPrice(lvl);
          return (
            <g key={i}>
              <line x1={padL} x2={W - padR} y1={y} y2={y} stroke="rgba(255,255,255,0.06)" strokeWidth={1} />
              <text x={W - padR + 5} y={y + 3} fill="#777" fontSize={9} fontFamily="monospace">
                {lvl.toFixed(decimals)}
              </text>
            </g>
          );
        })}

        {open5m != null && (
          <g>
            <line x1={padL} x2={W - padR} y1={yPrice(open5m)} y2={yPrice(open5m)} stroke="#ffb000" strokeWidth={1.1} strokeDasharray="4 3" />
            <rect x={W - padR + 2} y={yPrice(open5m) - 7} width={66} height={14} fill="#3a2800" stroke="#ffb000" strokeWidth={0.7} />
            <text x={W - padR + 5} y={yPrice(open5m) + 3} fill="#ffb000" fontSize={8.5} fontWeight={700} fontFamily="monospace">
              5M {open5m.toFixed(decimals)}
            </text>
          </g>
        )}

        {areaPath && <path d={areaPath} fill={fillCol} />}
        <path d={linePath} fill="none" stroke={strokeCol} strokeWidth={2} strokeLinejoin="round" />

        {/* Live horizontal dashed line + pulsing dot + moving price badge */}
        <line x1={padL} x2={W - padR} y1={yPrice(lastP)} y2={yPrice(lastP)} stroke={strokeCol} strokeWidth={0.9} strokeDasharray="2 2" />
        <circle cx={xAt(pts.length - 1)} cy={yPrice(lastP)} r={6} fill={fillCol} />
        <circle cx={xAt(pts.length - 1)} cy={yPrice(lastP)} r={3} fill={strokeCol} stroke="#000" strokeWidth={0.8} />
        <rect x={W - padR + 2} y={yPrice(lastP) - 8} width={66} height={16} rx={2} fill={strokeCol} />
        <text x={W - padR + 5} y={yPrice(lastP) + 3.5} fill="#000" fontSize={9} fontWeight={800} fontFamily="monospace">
          {lastP.toFixed(decimals)}
        </text>
      </svg>
      <div style={{ display: 'flex', gap: 14, fontSize: 10, color: 'var(--txt-dim)', padding: '2px 4px 0' }}>
        <span><span style={{ color: strokeCol }}>●</span> Nhịp khớp realtime (4 nhịp/giây)</span>
        <span><span style={{ color: '#ffb000' }}>┄┄</span> Mốc mở nến 5m</span>
        <span style={{ marginLeft: 'auto' }}>Biên độ hiển thị: ${(maxP - minP).toFixed(decimals)}</span>
      </div>
    </div>
  );
}

function CandlestickSvg({
  candles,
  open5m,
  price,
  height = 215,
  decimals = 1,
  symbolLabel = 'BTC',
}: {
  candles: Candle[];
  open5m?: number;
  price?: number;
  height?: number;
  decimals?: number;
  symbolLabel?: string;
}) {
  if (!candles.length) {
    return (
      <div style={{ height, display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--txt-dim)' }}>
        Đang tải dữ liệu nến {symbolLabel}...<span className="caret">_</span>
      </div>
    );
  }

  const W = 720;
  const H = height;
  const padL = 8;
  const padR = 64;
  const padT = 12;
  const padB = 22;
  const chartW = W - padL - padR;
  const chartH = H - padT - padB;
  const priceH = chartH * 0.78;
  const volTop = padT + priceH + 6;
  const volH = chartH - priceH - 6;

  let minP = Math.min(...candles.map((c) => c.l));
  let maxP = Math.max(...candles.map((c) => c.h));
  if (open5m != null) {
    minP = Math.min(minP, open5m);
    maxP = Math.max(maxP, open5m);
  }
  const minSpan = symbolLabel === 'ETH' ? 0.5 : 5;
  const span = Math.max(maxP - minP, minSpan);
  minP -= span * 0.08;
  maxP += span * 0.08;

  const maxV = Math.max(...candles.map((c) => c.v), 1e-6);
  const yPrice = (p: number) => padT + ((maxP - p) / (maxP - minP)) * priceH;
  const stepX = chartW / candles.length;
  const bodyW = Math.max(3, Math.min(14, stepX * 0.62));

  const ema5 = calcEmaSeries(candles, 5);
  const ema13 = calcEmaSeries(candles, 13);
  const emaPath = (series: number[]) =>
    series
      .map((val, i) => `${i === 0 ? 'M' : 'L'} ${(padL + i * stepX + stepX / 2).toFixed(1)} ${yPrice(val).toFixed(1)}`)
      .join(' ');

  const gridLevels = [0, 0.25, 0.5, 0.75, 1].map((t) => maxP - t * (maxP - minP));

  return (
    <div style={{ width: '100%' }}>
      <svg viewBox={`0 0 ${W} ${H}`} style={{ width: '100%', height: H, display: 'block' }}>
        {/* Horizontal Grid + Price Labels */}
        {gridLevels.map((lvl, i) => {
          const y = yPrice(lvl);
          return (
            <g key={i}>
              <line x1={padL} x2={W - padR} y1={y} y2={y} stroke="rgba(255,255,255,0.06)" strokeWidth={1} />
              <text x={W - padR + 5} y={y + 3} fill="#777" fontSize={9} fontFamily="monospace">
                {lvl.toFixed(decimals === 2 ? 1 : 0)}
              </text>
            </g>
          );
        })}

        {/* 5m Open Reference Line */}
        {open5m != null && (
          <g>
            <line
              x1={padL}
              x2={W - padR}
              y1={yPrice(open5m)}
              y2={yPrice(open5m)}
              stroke="#ffb000"
              strokeWidth={1}
              strokeDasharray="4 3"
            />
            <rect x={W - padR + 2} y={yPrice(open5m) - 7} width={58} height={14} fill="#3a2800" stroke="#ffb000" strokeWidth={0.7} />
            <text x={W - padR + 5} y={yPrice(open5m) + 3} fill="#ffb000" fontSize={8.5} fontWeight={700} fontFamily="monospace">
              5M {open5m.toFixed(decimals === 2 ? 1 : 0)}
            </text>
          </g>
        )}

        {/* Volume Bars */}
        {candles.map((c, i) => {
          const x = padL + i * stepX + (stepX - bodyW) / 2;
          const h = (c.v / maxV) * volH;
          const up = c.c >= c.o;
          return (
            <rect
              key={`v-${i}`}
              x={x}
              y={volTop + volH - h}
              width={bodyW}
              height={Math.max(1, h)}
              fill={up ? 'rgba(0, 230, 118, 0.25)' : 'rgba(255, 77, 77, 0.25)'}
            />
          );
        })}

        {/* Candlesticks */}
        {candles.map((c, i) => {
          const cx = padL + i * stepX + stepX / 2;
          const up = c.c >= c.o;
          const color = up ? '#00e676' : '#ff4d4d';
          const yTop = yPrice(Math.max(c.o, c.c));
          const yBot = yPrice(Math.min(c.o, c.c));
          return (
            <g key={`c-${i}`}>
              <line x1={cx} x2={cx} y1={yPrice(c.h)} y2={yPrice(c.l)} stroke={color} strokeWidth={1.1} />
              <rect
                x={cx - bodyW / 2}
                y={yTop}
                width={bodyW}
                height={Math.max(1.5, yBot - yTop)}
                fill={color}
              />
            </g>
          );
        })}

        {/* EMA5 (Cyan) & EMA13 (Amber) */}
        <path d={emaPath(ema5)} fill="none" stroke="#38bdf8" strokeWidth={1.4} />
        <path d={emaPath(ema13)} fill="none" stroke="#f59e0b" strokeWidth={1.4} />

        {/* Live Price Line + Moving Price Tag & Pulsing Tip */}
        {price != null && (() => {
          const isUpNow = open5m != null ? price >= open5m : true;
          const liveCol = isUpNow ? '#00e676' : '#ff4d4d';
          const lastCx = padL + (candles.length - 1) * stepX + stepX / 2;
          const yNow = yPrice(price);
          return (
            <g>
              <line
                x1={padL}
                x2={W - padR}
                y1={yNow}
                y2={yNow}
                stroke={liveCol}
                strokeWidth={1.1}
                strokeDasharray="3 2"
              />
              <circle cx={lastCx} cy={yNow} r={5.5} fill={isUpNow ? 'rgba(0,230,118,0.28)' : 'rgba(255,77,77,0.28)'} />
              <circle cx={lastCx} cy={yNow} r={2.6} fill={liveCol} stroke="#000" strokeWidth={0.7} />
              <rect x={W - padR + 2} y={yNow - 8} width={60} height={16} rx={2} fill={liveCol} />
              <text x={W - padR + 5} y={yNow + 3.5} fill="#000" fontSize={8.8} fontWeight={800} fontFamily="monospace">
                {price.toFixed(decimals)}
              </text>
            </g>
          );
        })()}

        {/* Time Labels */}
        {candles.map((c, i) => {
          if (i % Math.max(1, Math.floor(candles.length / 6)) !== 0 && i !== candles.length - 1) return null;
          const cx = padL + i * stepX + stepX / 2;
          const d = new Date(c.t * 1000);
          const lbl = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
          return (
            <text key={`t-${i}`} x={cx} y={H - 5} textAnchor="middle" fill="#666" fontSize={8.5} fontFamily="monospace">
              {lbl}
            </text>
          );
        })}
      </svg>
      <div style={{ display: 'flex', gap: 14, fontSize: 10, color: 'var(--txt-dim)', padding: '2px 4px 0' }}>
        <span><span style={{ color: '#38bdf8' }}>━━</span> EMA(5)</span>
        <span><span style={{ color: '#f59e0b' }}>━━</span> EMA(13)</span>
        <span><span style={{ color: '#ffb000' }}>┄┄</span> Mốc mở nến 5m</span>
        <span style={{ marginLeft: 'auto' }}>Cột dưới: Khối lượng (Vol)</span>
      </div>
    </div>
  );
}

function AssistantBanner({ analysis }: { analysis: AssistantAnalysis | null }) {
  if (!analysis || !analysis.ok) {
    return (
      <div style={{ padding: '14px 4px', color: 'var(--txt-dim)' }}>
        {analysis?.summary_vi || 'Đang tải dữ liệu BTC realtime để phân tích...'}
        <span className="caret">_</span>
      </div>
    );
  }

  const dir = analysis.direction;
  const accent =
    dir === 'UP'
      ? 'var(--green)'
      : dir === 'DOWN'
        ? 'var(--red)'
        : 'var(--amber)';
  const bg =
    dir === 'UP'
      ? 'rgba(0, 230, 118, 0.08)'
      : dir === 'DOWN'
        ? 'rgba(255, 77, 77, 0.08)'
        : 'rgba(255, 176, 0, 0.08)';

  const upPct = Math.round((analysis.est_up_prob ?? 0.5) * 100);
  const downPct = 100 - upPct;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10, padding: '4px 0' }}>
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '10px 12px',
          border: `1px solid ${accent}`,
          background: bg,
        }}
      >
        <div>
          <div style={{ fontSize: 10, color: 'var(--txt-dim)', letterSpacing: '1px' }}>
            NHẬN ĐỊNH HIỆN TẠI
          </div>
          <div style={{ fontSize: 20, fontWeight: 700, color: accent, marginTop: 2 }}>
            {analysis.signal}
          </div>
        </div>
        <div style={{ textAlign: 'right' }}>
          <div style={{ fontSize: 10, color: 'var(--txt-dim)', letterSpacing: '1px' }}>
            ĐỘ TIN CẬY
          </div>
          <div style={{ fontSize: 22, fontWeight: 700, color: accent }}>
            {analysis.confidence}%
          </div>
          <div style={{ fontSize: 10, color: 'var(--txt-dim)' }}>
            Điểm tổng: {analysis.score > 0 ? `+${analysis.score}` : analysis.score} / 100
          </div>
        </div>
      </div>

      {/* Probability Bar */}
      <div>
        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, marginBottom: 4 }}>
          <span style={{ color: 'var(--green)', fontWeight: 600 }}>TĂNG (UP): {upPct}%</span>
          <span style={{ color: 'var(--red)', fontWeight: 600 }}>GIẢM (DOWN): {downPct}%</span>
        </div>
        <div style={{ height: 8, background: 'var(--red)', display: 'flex', overflow: 'hidden', borderRadius: 2 }}>
          <div style={{ width: `${upPct}%`, background: 'var(--green)', transition: 'width 0.3s ease' }} />
        </div>
      </div>

      {/* Vietnamese Summary */}
      <div
        style={{
          padding: '8px 10px',
          background: 'rgba(255,255,255,0.03)',
          borderLeft: `3px solid ${accent}`,
          fontSize: 12,
          lineHeight: 1.5,
          color: 'var(--txt-hi)',
        }}
      >
        {analysis.summary_vi}
      </div>

      {/* Caution Note */}
      <div
        style={{
          padding: '6px 10px',
          background: 'rgba(255, 176, 0, 0.06)',
          border: '1px dashed var(--border-hi)',
          fontSize: 11,
          lineHeight: 1.45,
          color: 'var(--amber)',
        }}
      >
        ⚠ {analysis.caution_vi}
      </div>
    </div>
  );
}

function CenterBottomTabs({
  council,
  factors,
  ethCouncil,
  ethFactors,
  btcEnabled,
  ethEnabled,
  tf,
  onOpenFullReport,
}: {
  council: BotCouncil | null;
  factors: AssistantFactor[];
  ethCouncil: BotCouncil | null;
  ethFactors: AssistantFactor[];
  btcEnabled: boolean;
  ethEnabled: boolean;
  tf: '1m' | '5m';
  onOpenFullReport: () => void;
}) {
  const [tab, setTab] = useState<'council' | 'factors'>('council');
  const showBtc = btcEnabled || !ethEnabled;
  const showEth = ethEnabled;

  const btn = (id: 'council' | 'factors', label: string) => (
    <button
      onClick={() => setTab(id)}
      style={{
        padding: '3px 10px',
        background: tab === id ? 'var(--amber)' : 'transparent',
        color: tab === id ? '#000' : 'var(--txt-dim)',
        border: `1px solid ${tab === id ? 'var(--amber)' : 'var(--border-hi)'}`,
        fontSize: 10,
        fontWeight: 700,
        cursor: 'pointer',
        fontFamily: 'inherit',
        letterSpacing: '0.6px',
      }}
    >
      {label}
    </button>
  );

  return (
    <div
      style={{
        border: '1px solid var(--border)',
        background: 'var(--bg-panel)',
        display: 'flex',
        flexDirection: 'column',
        flex: 1,
        minHeight: 0,
      }}
    >
      <div
        style={{
          ...panelTitleStyle,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
        }}
      >
        <span>
          {tab === 'council'
            ? showBtc && showEth
              ? `HỘI ĐỒNG BOT ĐỘC LẬP · BTC & ETH (${tf.toUpperCase()})`
              : showEth
                ? `HỘI ĐỒNG 4 BOT ETH · KHUNG 5M`
                : `HỘI ĐỒNG 5 BOT ĐỘC LẬP · KHUNG ${tf.toUpperCase()}`
            : `PHÂN TÍCH CHI TIẾT CÁC YẾU TỐ · ${tf.toUpperCase()}`}
        </span>
        <div style={{ display: 'flex', gap: 4 }}>
          {btn('council', showBtc && showEth ? 'HỘI ĐỒNG BTC + ETH' : showEth ? 'HỘI ĐỒNG ETH' : 'HỘI ĐỒNG 5 BOT')}
          {btn('factors', 'CHỈ BÁO CHI TIẾT')}
          <button
            onClick={onOpenFullReport}
            style={{
              padding: '3px 8px',
              background: '#001a0d',
              color: 'var(--green)',
              border: '1px solid var(--green)',
              fontSize: 10,
              fontWeight: 700,
              cursor: 'pointer',
              fontFamily: 'inherit',
            }}
          >
            ⛶ FULL MÀN HÌNH
          </button>
        </div>
      </div>
      <div style={{ padding: '6px 10px', flex: 1, overflow: 'auto' }}>
        {tab === 'council' ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            {showBtc && (
              <div>
                {showEth && (
                  <div style={{ fontSize: 10.5, fontWeight: 800, color: 'var(--amber-bright)', letterSpacing: '0.8px', marginBottom: 4 }}>
                    ₿ HỘI ĐỒNG 5 BOT · BTC/USDT
                  </div>
                )}
                <CouncilPanel council={council} />
              </div>
            )}
            {showEth && (
              <div style={showBtc ? { paddingTop: 10, borderTop: '1px dashed rgba(96,165,250,0.45)' } : undefined}>
                <div style={{ fontSize: 10.5, fontWeight: 800, color: '#60a5fa', letterSpacing: '0.8px', marginBottom: 4 }}>
                  Ξ HỘI ĐỒNG 4 BOT · ETH/USDT 5M
                </div>
                <CouncilPanel council={ethCouncil} />
              </div>
            )}
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            {showBtc && (
              <div>
                {showEth && (
                  <div style={{ fontSize: 10.5, fontWeight: 800, color: 'var(--amber-bright)', marginBottom: 4 }}>
                    ₿ CHỈ BÁO BTC/USDT
                  </div>
                )}
                <FactorsTable factors={factors} />
              </div>
            )}
            {showEth && (
              <div style={showBtc ? { paddingTop: 10, borderTop: '1px dashed rgba(96,165,250,0.45)' } : undefined}>
                <div style={{ fontSize: 10.5, fontWeight: 800, color: '#60a5fa', marginBottom: 4 }}>
                  Ξ CHỈ BÁO ETH/USDT 5M
                </div>
                <FactorsTable factors={ethFactors} />
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function CouncilPanel({ council }: { council: BotCouncil | null }) {
  if (!council || !council.bots.length) {
    return <Empty>Đang thu thập biểu quyết từ 5 bot...<span className="caret">_</span></Empty>;
  }

  const cDir = council.consensus_direction;
  const cColor =
    cDir === 'UP'
      ? 'var(--green)'
      : cDir === 'DOWN'
        ? 'var(--red)'
        : 'var(--amber)';
  const cBg =
    cDir === 'UP'
      ? 'rgba(0, 230, 118, 0.08)'
      : cDir === 'DOWN'
        ? 'rgba(255, 77, 77, 0.08)'
        : 'rgba(255, 176, 0, 0.08)';

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '6px 10px',
          border: `1px solid ${cColor}`,
          background: cBg,
        }}
      >
        <div>
          <span style={{ color: cColor, fontWeight: 700, fontSize: 13 }}>
            {council.consensus_label}
          </span>
          <span style={{ color: 'var(--txt-dim)', fontSize: 10.5, marginLeft: 10 }}>
            {council.consensus_strength}
          </span>
          {council.regime_label && (
            <span
              style={{
                marginLeft: 8,
                padding: '1px 6px',
                fontSize: 9.5,
                fontWeight: 700,
                border: `1px solid ${
                  council.regime === 'TRENDING'
                    ? 'var(--blue)'
                    : council.regime === 'RANGING'
                      ? 'var(--amber)'
                      : 'var(--border-hi)'
                }`,
                color:
                  council.regime === 'TRENDING'
                    ? 'var(--blue)'
                    : council.regime === 'RANGING'
                      ? 'var(--amber-bright)'
                      : 'var(--txt-dim)',
              }}
            >
              {council.regime_label}
            </span>
          )}
        </div>
        <div style={{ display: 'flex', gap: 8, fontSize: 11, fontWeight: 700 }}>
          <span style={{ color: 'var(--green)' }}>▲ {council.up_votes}</span>
          <span style={{ color: 'var(--red)' }}>▼ {council.down_votes}</span>
          <span style={{ color: 'var(--amber)' }}>● {council.neutral_votes}</span>
        </div>
      </div>

      <div style={{ overflowX: 'auto', width: '100%' }}>
        <table style={tableStyle}>
          <thead>
            <tr>
              <Th>BOT / TRƯỜNG PHÁI</Th>
              <Th>CHỌN</Th>
              <Th right>TIN CẬY</Th>
              <Th right>WIN-RATE 5M</Th>
              <Th>NHẬN XÉT</Th>
            </tr>
          </thead>
          <tbody>
            {council.bots.map((b) => {
              const bColor =
                b.direction === 'UP'
                  ? 'var(--green)'
                  : b.direction === 'DOWN'
                    ? 'var(--red)'
                    : 'var(--amber)';
              const bLabel =
                b.direction === 'UP'
                  ? 'TĂNG'
                  : b.direction === 'DOWN'
                    ? 'GIẢM'
                    : 'CHỜ';
              const wr = b.winrate;
              const wrTxt =
                wr && wr.win_rate_pct != null
                  ? `${wr.win_rate_pct}% (${wr.wins}W/${wr.losses}L)`
                  : wr && wr.pending > 0
                    ? `Chờ (${wr.pending})`
                    : '—';
              const wrColor =
                wr && wr.win_rate_pct != null
                  ? wr.win_rate_pct >= 55
                    ? 'var(--green)'
                    : wr.win_rate_pct < 48
                      ? 'var(--red)'
                      : 'var(--txt)'
                  : 'var(--txt-dim)';
              return (
                <tr key={b.id}>
                  <Td>
                    <div style={{ fontWeight: 700, color: 'var(--txt-hi)' }}>{b.name}</div>
                    <div style={{ fontSize: 9.5, color: 'var(--txt-dim)' }}>{b.style}</div>
                  </Td>
                  <Td color={bColor} bold>{bLabel}</Td>
                  <Td right bold>{b.confidence}%</Td>
                  <Td right color={wrColor}>{wrTxt}</Td>
                  <Td dim wrap>{b.reason}</Td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function FactorsTable({ factors }: { factors: AssistantFactor[] }) {
  if (!factors.length) {
    return <Empty>Đang tính toán các chỉ báo...<span className="caret">_</span></Empty>;
  }
  return (
    <table style={tableStyle}>
      <thead>
        <tr>
          <Th>YẾU TỐ</Th>
          <Th right>GIÁ TRỊ</Th>
          <Th>HƯỚNG</Th>
          <Th>NHẬN XÉT</Th>
        </tr>
      </thead>
      <tbody>
        {factors.map((f, i) => {
          const biasColor =
            f.bias === 'UP'
              ? 'var(--green)'
              : f.bias === 'DOWN'
                ? 'var(--red)'
                : 'var(--amber)';
          const biasLabel =
            f.bias === 'UP' ? 'TĂNG' : f.bias === 'DOWN' ? 'GIẢM' : 'TRUNG TÍNH';
          return (
            <tr key={i}>
              <Td>{f.label}</Td>
              <Td right bold>{f.value}</Td>
              <Td color={biasColor} bold>{biasLabel}</Td>
              <Td dim wrap>{f.detail}</Td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function SimulatorPanel({
  sim,
  livePrice,
  bookUp,
  bookDown,
  now,
}: {
  sim: SimState | null;
  livePrice: number | null;
  bookUp: Book | null;
  bookDown: Book | null;
  now: number;
}) {
  const [stake, setStake] = useState<number>(1);
  const [payoutMode, setPayoutMode] = useState<'dynamic' | '0.8' | '0.85'>('dynamic');
  const [mode, setMode] = useState<'window' | '5m'>('window');
  const [busy, setBusy] = useState<boolean>(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [showCapitalBox, setShowCapitalBox] = useState<boolean>(false);
  const [customCapital, setCustomCapital] = useState<number>(10);
  const [customAutoStake, setCustomAutoStake] = useState<number>(1);

  const capitalPresets = [10, 50, 100, 500, 1000];
  const autoStakeVal = sim?.auto_stake ?? 1;
  const strategyMode = sim?.strategy_mode ?? 'v3';
  const presets = [0.5, 1, 2, 5, 10, 25];

  const handleSwitchStrategy = async (nextMode: 'v3' | 'sniper30s') => {
    setBusy(true);
    try {
      await setSimStrategyMode(nextMode);
      setMsg(
        nextMode === 'sniper30s'
          ? 'Đã chuyển sang 🎯 SĂN LẬT KÈO 30S CUỐI (mua cửa ngược $0.01–$0.05 ăn x20–x98)!'
          : 'Đã chuyển về 🤖 AURA v4 CHUẨN (ML + ADX + CVD · Dải giá $0.38–$0.62).',
      );
    } finally {
      setBusy(false);
    }
  };
  const calcPayout = (ask: number | null | undefined) => {
    if (payoutMode !== 'dynamic') return Number(payoutMode);
    if (ask != null && ask >= 0.08 && ask <= 0.94) {
      return ((1 - ask) / ask) * 0.98;
    }
    return 0.8;
  };
  const upRate = calcPayout(bookUp?.best_ask);
  const downRate = calcPayout(bookDown?.best_ask);

  const handleBet = async (side: 'UP' | 'DOWN') => {
    setBusy(true);
    setMsg(null);
    try {
      const r = await placeSimBet({
        side,
        stake,
        payout_rate: payoutMode === 'dynamic' ? 'dynamic' : Number(payoutMode),
        dynamic_odds: payoutMode === 'dynamic',
        mode,
        entry_price: livePrice ?? undefined,
      });
      if (!r.ok) {
        setMsg(r.error || 'Không đặt được lệnh giả lập.');
      } else {
        setMsg(`Đã đặt ${side === 'UP' ? 'TĂNG' : 'GIẢM'} $${stake} @ $${livePrice?.toFixed(1) ?? '—'}`);
      }
    } catch (e) {
      setMsg(String(e));
    } finally {
      setBusy(false);
    }
  };

  const handleApplyCapital = async () => {
    const cap = Math.max(1, Number(customCapital) || 10);
    const ast = Math.max(0.5, Math.min(cap, Number(customAutoStake) || Math.max(0.5, +(cap * 0.1).toFixed(2))));
    setBusy(true);
    try {
      await resetSim(cap, ast);
      setStake(ast);
      setShowCapitalBox(false);
      setMsg(`Đã đặt lại vốn $${cap.toFixed(2)} (Bot tự đánh $${ast}/lệnh) — Bắt đầu phiên mới!`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      style={{
        border: '1px solid var(--border)',
        background: 'var(--bg-panel)',
        display: 'flex',
        flexDirection: 'column',
      }}
    >
      <div
        style={{
          ...panelTitleStyle,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 6,
        }}
      >
        <span>
          🤖 AURA AUTO-SIM · ${autoStakeVal}/LỆNH (VỐN ${(sim?.initial_balance ?? 10).toFixed(0)}) · {sim?.auto_running ? 'ĐANG CHẠY' : 'ĐÃ VỀ $0'}
        </span>
        <button
          onClick={() => setShowCapitalBox((v) => !v)}
          disabled={busy}
          style={{
            background: showCapitalBox ? 'var(--amber)' : 'rgba(255,176,0,0.12)',
            color: showCapitalBox ? '#000' : 'var(--amber-bright)',
            border: '1px solid var(--amber)',
            padding: '1px 7px',
            fontSize: 9.5,
            fontWeight: 700,
            cursor: 'pointer',
            fontFamily: 'inherit',
          }}
        >
          {showCapitalBox ? '✕ ĐÓNG' : '⚙ ĐẶT LẠI VỐN'}
        </button>
      </div>

      {showCapitalBox && (
        <div
          style={{
            padding: '8px 10px',
            background: '#0b0e12',
            borderBottom: '1px solid var(--amber)',
            display: 'flex',
            flexDirection: 'column',
            gap: 6,
            fontSize: 10.5,
          }}
        >
          <div style={{ color: 'var(--amber-bright)', fontWeight: 700 }}>
            TÙY CHỌN VỐN GIẢ LẬP &amp; MỨC BOT TỰ ĐÁNH
          </div>
          <div style={{ display: 'flex', gap: 4 }}>
            {capitalPresets.map((c) => (
              <button
                key={c}
                onClick={() => {
                  setCustomCapital(c);
                  setCustomAutoStake(Math.max(0.5, +(c * 0.1).toFixed(2)));
                }}
                style={{
                  flex: 1,
                  padding: '3px 0',
                  background: customCapital === c ? 'var(--amber)' : 'transparent',
                  color: customCapital === c ? '#000' : 'var(--txt)',
                  border: `1px solid ${customCapital === c ? 'var(--amber)' : 'var(--border-hi)'}`,
                  fontSize: 10,
                  fontWeight: 700,
                  cursor: 'pointer',
                  fontFamily: 'inherit',
                }}
              >
                ${c}
              </button>
            ))}
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6 }}>
            <label style={{ display: 'flex', flexDirection: 'column', gap: 2, color: 'var(--txt-dim)', fontSize: 10 }}>
              Vốn ban đầu ($)
              <input
                type="number"
                min={1}
                step={1}
                value={customCapital}
                onChange={(e) => setCustomCapital(Number(e.target.value) || 1)}
                style={{
                  background: '#050505',
                  color: 'var(--txt-hi)',
                  border: '1px solid var(--border-hi)',
                  padding: '4px 6px',
                  fontSize: 12,
                  fontWeight: 700,
                  fontFamily: 'inherit',
                }}
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: 2, color: 'var(--txt-dim)', fontSize: 10 }}>
              Bot đánh mỗi lệnh ($)
              <input
                type="number"
                min={0.5}
                step={0.5}
                value={customAutoStake}
                onChange={(e) => setCustomAutoStake(Number(e.target.value) || 0.5)}
                style={{
                  background: '#050505',
                  color: 'var(--txt-hi)',
                  border: '1px solid var(--border-hi)',
                  padding: '4px 6px',
                  fontSize: 12,
                  fontWeight: 700,
                  fontFamily: 'inherit',
                }}
              />
            </label>
          </div>
          <button
            onClick={handleApplyCapital}
            disabled={busy}
            style={{
              padding: '6px 10px',
              background: 'var(--green)',
              color: '#000',
              border: 'none',
              fontWeight: 800,
              fontSize: 11,
              cursor: busy ? 'wait' : 'pointer',
              fontFamily: 'inherit',
            }}
          >
            ✓ ÁP DỤNG VỐN ${customCapital} (${customAutoStake}/LỆNH) · TẠO PHIÊN MỚI
          </button>
        </div>
      )}

      <div style={{ padding: '8px 10px', display: 'flex', flexDirection: 'column', gap: 7 }}>
        {/* 1-Click Strategy Mode Switcher */}
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 4 }}>
          <button
            onClick={() => handleSwitchStrategy('v3')}
            disabled={busy}
            style={{
              padding: '4px 6px',
              background: strategyMode === 'v3' ? 'var(--amber)' : 'transparent',
              color: strategyMode === 'v3' ? '#000' : 'var(--txt-dim)',
              border: `1px solid ${strategyMode === 'v3' ? 'var(--amber)' : 'var(--border-hi)'}`,
              fontSize: 10,
              fontWeight: 700,
              cursor: 'pointer',
              fontFamily: 'inherit',
            }}
          >
            🤖 AURA v4 (CHUẨN)
          </button>
          <button
            onClick={() => handleSwitchStrategy('sniper30s')}
            disabled={busy}
            style={{
              padding: '4px 6px',
              background: strategyMode === 'sniper30s' ? 'var(--purple)' : 'transparent',
              color: strategyMode === 'sniper30s' ? '#000' : 'var(--txt-dim)',
              border: `1px solid ${strategyMode === 'sniper30s' ? 'var(--purple)' : 'var(--border-hi)'}`,
              fontSize: 10,
              fontWeight: 700,
              cursor: 'pointer',
              fontFamily: 'inherit',
            }}
          >
            🎯 SĂN LẬT KÈO 30S (x20–x98)
          </button>
        </div>

        {/* BIG BLINKING BOT PICK BANNER */}
        {(() => {
          const active = sim?.open_trades?.[0] ?? null;
          if (active) {
            const isUp = active.side === 'UP';
            const rem = Math.max(0, active.settle_ts - now);
            const winning =
              livePrice != null &&
              ((isUp && livePrice > active.entry_price) ||
                (!isUp && livePrice < active.entry_price));
            const accent = isUp ? 'var(--green)' : 'var(--red)';
            return (
              <div
                className={isUp ? 'bot-pick-up' : 'bot-pick-down'}
                style={{
                  padding: '8px 12px',
                  border: `2px solid ${accent}`,
                  display: 'flex',
                  flexWrap: 'wrap',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 8,
                }}
              >
                <div style={{ flex: '1 1 200px', minWidth: 0 }}>
                  <div style={{ fontSize: 10, color: 'var(--txt-hi)', letterSpacing: '0.8px', fontWeight: 700 }}>
                    {active.source === 'AUTO' ? '🤖 PHIÊN NÀY BOT ĐÃ CHỌN' : '🎯 LỆNH ĐANG CHẠY'}
                  </div>
                  <div style={{ fontSize: 17, fontWeight: 800, color: accent, letterSpacing: '0.5px', marginTop: 1 }}>
                    {isUp ? '▲ TĂNG (UP)' : '▼ GIẢM (DOWN)'} · ${active.stake}
                  </div>
                  <div style={{ fontSize: 10.5, color: 'var(--txt)', marginTop: 2, wordBreak: 'break-word', lineHeight: 1.4 }}>
                    Vào @ <strong>${active.entry_price.toFixed(1)}</strong>
                    {active.reason ? ` · ${active.reason}` : ''}
                  </div>
                  <div style={{ fontSize: 10, color: 'var(--amber-bright)', marginTop: 2, fontWeight: 600 }}>
                    Tỷ lệ thắng Bot: {sim?.win_rate_pct != null ? `${sim.win_rate_pct}%` : '—'} ({sim?.wins ?? 0}W/{sim?.losses ?? 0}L · Hòa vốn &gt;55.6%)
                  </div>
                </div>
                <div style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                  <div style={{ fontSize: 10, color: 'var(--txt-dim)' }}>CHỐT SAU</div>
                  <div style={{ fontSize: 16, fontWeight: 700, color: 'var(--txt-hi)' }}>{fmtDur(rem)}</div>
                  <div style={{ fontSize: 11, fontWeight: 700, color: winning ? 'var(--green)' : 'var(--red)' }}>
                    {winning
                      ? `ĐANG THẮNG +$${(active.stake * active.payout_rate).toFixed(1)} (+${(active.payout_rate * 100).toFixed(0)}%)`
                      : `ĐANG THUA -$${active.stake}`}
                  </div>
                </div>
              </div>
            );
          }
          const last = sim?.history?.[0] ?? null;
          return (
            <div
              className="bot-pick-wait"
              style={{
                padding: '7px 12px',
                border: '1px solid var(--amber)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                fontSize: 11,
                gap: 8,
              }}
            >
              <div>
                <div style={{ color: 'var(--amber-bright)', fontWeight: 700 }}>
                  {sim?.wait_reason?.startsWith('BỎ QUA')
                    ? '⏭️ AURA v5 KHÔNG CHỌN PHIÊN NÀY (ĐỨNG NGOÀI)'
                    : '⏳ AURA v5 ĐANG DÒ KÈO CHUẨN (Đợi 30s · $0.38–$0.62)...'}
                </div>
                <div style={{ fontSize: 10.5, color: 'var(--txt)', marginTop: 2 }}>
                  {sim?.wait_reason || 'Đang quét 3 Bot chuẩn & độ lệch giá Binance...'}
                </div>
                <div style={{ fontSize: 10, color: 'var(--txt-dim)', marginTop: 2 }}>
                  Tỷ lệ thắng Aura: <strong style={{ color: (sim?.win_rate_pct ?? 0) >= 54 ? 'var(--green)' : 'var(--red)' }}>{sim?.win_rate_pct != null ? `${sim.win_rate_pct}%` : '—'}</strong> ({sim?.wins ?? 0}W/{sim?.losses ?? 0}L · Chỉ vào kèo ăn ≥ +82%)
                </div>
              </div>
              {last && (
                <span style={{ color: 'var(--txt-dim)', fontSize: 10, whiteSpace: 'nowrap' }}>
                  Phiên trước: {last.side === 'UP' ? 'TĂNG' : 'GIẢM'} ({last.status === 'WIN' ? `+$${last.pnl}` : `-$${Math.abs(last.pnl)}`})
                </span>
              )}
            </div>
          );
        })()}

        {/* Autonomous Session Status Strip (No Disconnect Button) */}
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            padding: '4px 8px',
            background: sim?.auto_running ? 'rgba(0, 230, 118, 0.08)' : 'rgba(255, 77, 77, 0.1)',
            border: `1px solid ${sim?.auto_running ? 'var(--green)' : 'var(--red)'}`,
            fontSize: 10.5,
          }}
        >
          <span style={{ color: sim?.auto_running ? 'var(--green)' : 'var(--red)', fontWeight: 700 }}>
            {sim?.auto_running
              ? `● PHIÊN #${sim?.session?.id ?? 1} ĐANG CHẠY · TỰ ĐẶT $${autoStakeVal}/NẾN 5M`
              : `⛔ PHIÊN #${sim?.session?.id ?? 1} KẾT THÚC — TÀI KHOẢN VỀ $0`}
          </span>
          <span style={{ color: 'var(--txt-dim)' }}>
            Đỉnh: <strong style={{ color: 'var(--amber)' }}>${(sim?.session?.peak_balance ?? sim?.equity ?? 1000).toFixed(2)}</strong>
          </span>
        </div>

        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
          <div>
            <div style={{ fontSize: 9.5, color: 'var(--txt-dim)' }}>
              SỐ DƯ KHẢ DỤNG {sim && sim.locked_stake > 0 ? `(ĐANG CƯỢC $${sim.locked_stake.toFixed(0)})` : ''}
            </div>
            <div style={{ fontSize: 18, fontWeight: 700, color: 'var(--txt-hi)' }}>
              ${(sim?.balance ?? 1000).toFixed(2)}
            </div>
          </div>
          <div style={{ textAlign: 'right' }}>
            <div style={{ fontSize: 9.5, color: 'var(--txt-dim)' }}>
              LỜI/LỖ ({sim?.wins ?? 0}W/{sim?.losses ?? 0}L · {sim?.win_rate_pct != null ? `${sim.win_rate_pct}%` : '—'})
            </div>
            <div
              style={{
                fontSize: 14,
                fontWeight: 700,
                color:
                  (sim?.realized_pnl ?? 0) > 0
                    ? 'var(--green)'
                    : (sim?.realized_pnl ?? 0) < 0
                      ? 'var(--red)'
                      : 'var(--txt)',
              }}
            >
              {(sim?.realized_pnl ?? 0) >= 0 ? '+' : ''}${(sim?.realized_pnl ?? 0).toFixed(2)}
            </div>
          </div>
        </div>

        {/* Stake controls ($0.5 - $10) */}
        <div>
          <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10, color: 'var(--txt-dim)', marginBottom: 4 }}>
            <span>MỨC ĐẶT ($0.5 – $10)</span>
            <span>
              Tăng: <strong style={{ color: 'var(--green)' }}>+${(stake * upRate).toFixed(2)}</strong> · Giảm:{' '}
              <strong style={{ color: 'var(--red)' }}>+${(stake * downRate).toFixed(2)}</strong>
            </span>
          </div>
          <div style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
            <input
              type="number"
              min={0.5}
              max={10}
              step={0.5}
              value={stake}
              onChange={(e) => {
                const v = Math.max(0.5, Math.min(10, Number(e.target.value) || 0.5));
                setStake(v);
              }}
              style={{
                width: 62,
                background: '#0d0d0d',
                color: 'var(--txt-hi)',
                border: '1px solid var(--border-hi)',
                padding: '3px 6px',
                fontSize: 12,
                fontWeight: 700,
                fontFamily: 'inherit',
              }}
            />
            {presets.map((p) => (
              <button
                key={p}
                onClick={() => setStake(p)}
                style={{
                  flex: 1,
                  padding: '3px 0',
                  background: stake === p ? 'var(--amber)' : 'transparent',
                  color: stake === p ? '#000' : 'var(--txt-dim)',
                  border: `1px solid ${stake === p ? 'var(--amber)' : 'var(--border-hi)'}`,
                  fontSize: 10,
                  fontWeight: 700,
                  cursor: 'pointer',
                  fontFamily: 'inherit',
                }}
              >
                ${p}
              </button>
            ))}
          </div>
        </div>

        {/* Payout Rate & Expiry Mode */}
        <div style={{ display: 'flex', gap: 6, fontSize: 10 }}>
          <select
            value={payoutMode}
            onChange={(e) => setPayoutMode(e.target.value as 'dynamic' | '0.8' | '0.85')}
            style={{
              flex: 1,
              background: '#0d0d0d',
              color: 'var(--txt)',
              border: '1px solid var(--border-hi)',
              padding: '3px 5px',
              fontSize: 10,
              fontFamily: 'inherit',
            }}
          >
            <option value="dynamic">Tỷ lệ Động thực tế (Live Odds - 2% phí)</option>
            <option value="0.8">Cố định +80%</option>
            <option value="0.85">Cố định +85%</option>
          </select>
          <select
            value={mode}
            onChange={(e) => setMode(e.target.value as 'window' | '5m')}
            style={{
              flex: 1,
              background: '#0d0d0d',
              color: 'var(--txt)',
              border: '1px solid var(--border-hi)',
              padding: '3px 5px',
              fontSize: 10,
              fontFamily: 'inherit',
            }}
          >
            <option value="window">Chốt cuối nến 5m</option>
            <option value="5m">Chốt sau đúng 5 phút</option>
          </select>
        </div>

        {/* UP / DOWN Action Buttons */}
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6 }}>
          <button
            onClick={() => handleBet('UP')}
            disabled={busy || livePrice == null}
            style={{
              padding: '8px 6px',
              background: 'rgba(0, 230, 118, 0.16)',
              color: 'var(--green)',
              border: '1px solid var(--green)',
              fontWeight: 700,
              fontSize: 12,
              cursor: busy ? 'wait' : 'pointer',
              fontFamily: 'inherit',
            }}
          >
            ▲ ĐẶT TĂNG (${stake})
          </button>
          <button
            onClick={() => handleBet('DOWN')}
            disabled={busy || livePrice == null}
            style={{
              padding: '8px 6px',
              background: 'rgba(255, 77, 77, 0.16)',
              color: 'var(--red)',
              border: '1px solid var(--red)',
              fontWeight: 700,
              fontSize: 12,
              cursor: busy ? 'wait' : 'pointer',
              fontFamily: 'inherit',
            }}
          >
            ▼ ĐẶT GIẢM (${stake})
          </button>
        </div>

        {msg && (
          <div style={{ fontSize: 10.5, color: 'var(--amber)', padding: '2px 0' }}>
            {msg}
          </div>
        )}

        {/* Active Open Simulated Trades */}
        {sim && sim.open_trades.length > 0 && (
          <div style={{ borderTop: '1px dashed var(--border)', paddingTop: 5, display: 'flex', flexDirection: 'column', gap: 4 }}>
            <div style={{ fontSize: 9.5, color: 'var(--txt-dim)', letterSpacing: '0.6px' }}>
              LỆNH ĐANG CHẠY ({sim.open_trades.length})
            </div>
            {sim.open_trades.map((t) => {
              const rem = Math.max(0, t.settle_ts - now);
              const winning =
                livePrice != null &&
                ((t.side === 'UP' && livePrice > t.entry_price) ||
                  (t.side === 'DOWN' && livePrice < t.entry_price));
              return (
                <div
                  key={t.id}
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    fontSize: 10.5,
                    padding: '4px 6px',
                    background: winning ? 'rgba(0,230,118,0.08)' : 'rgba(255,77,77,0.08)',
                    borderLeft: `2px solid ${winning ? 'var(--green)' : 'var(--red)'}`,
                  }}
                >
                  <span>
                    <strong style={{ color: t.side === 'UP' ? 'var(--green)' : 'var(--red)' }}>
                      {t.source === 'AUTO' ? '🤖 ' : ''}{t.side === 'UP' ? 'TĂNG' : 'GIẢM'} ${t.stake}
                    </strong>{' '}
                    <span style={{ color: 'var(--txt-dim)' }}>@ ${t.entry_price.toFixed(1)}</span>
                    {t.reason && (
                      <span style={{ color: 'var(--txt-dim)', fontSize: 9.5, marginLeft: 6 }}>
                        ({t.reason})
                      </span>
                    )}
                  </span>
                  <span style={{ color: winning ? 'var(--green)' : 'var(--red)', fontWeight: 700 }}>
                    {winning ? `+$${(t.stake * t.payout_rate).toFixed(1)}` : `-$${t.stake}`} · {fmtDur(rem)}
                  </span>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
}

function CenterBottomSecondaryTabs({
  info,
  latestResult,
  tf,
  sim,
  futuresSim,
  winrate,
  binance,
  onOpenFuturesWorkspace,
  onOpenFuturesLive,
}: {
  info: LocalLLMInfo | null;
  latestResult: LocalLLMResult | null;
  tf: '1m' | '5m';
  sim: SimState | null;
  futuresSim: FuturesSimState | null;
  winrate: WinRateStats | null;
  binance: BinanceState | null;
  onOpenFuturesWorkspace?: () => void;
  onOpenFuturesLive?: () => void;
}) {
  const [tab, setTab] = useState<'binance' | 'sim_hist' | 'winrate' | 'llm'>('binance');
  const isLiveAuto = Boolean(binance?.auto_enabled);

  useEffect(() => {
    if (isLiveAuto && tab === 'sim_hist') {
      setTab('binance');
    }
  }, [isLiveAuto, tab]);

  const btn = (id: 'binance' | 'sim_hist' | 'winrate' | 'llm', label: string) => (
    <button
      onClick={() => setTab(id)}
      style={{
        flex: 1,
        padding: '4px 6px',
        background: tab === id ? 'var(--amber)' : 'transparent',
        color: tab === id ? '#000' : 'var(--txt-dim)',
        border: 'none',
        borderRight: '1px solid var(--border)',
        fontSize: 10,
        fontWeight: 700,
        cursor: 'pointer',
        fontFamily: 'inherit',
        letterSpacing: '0.5px',
      }}
    >
      {label}
    </button>
  );

  return (
    <div
      style={{
        border: '1px solid var(--border)',
        background: 'var(--bg-panel)',
        display: 'flex',
        flexDirection: 'column',
        flex: 1,
        minHeight: 0,
      }}
    >
      <div style={{ display: 'flex', borderBottom: '1px solid var(--border)', background: 'var(--border)' }}>
        {btn('binance', binance?.connected ? `⚡ PREDICTION ($${(binance.wallet_balance ?? 0).toFixed(2)})` : '⚡ BINANCE API')}
        <button
          onClick={() => onOpenFuturesWorkspace?.()}
          style={{
            flex: 1,
            padding: '4px 6px',
            background: 'rgba(56,189,248,0.14)',
            color: '#38bdf8',
            border: 'none',
            borderRight: '1px solid var(--border)',
            fontSize: 10,
            fontWeight: 800,
            cursor: 'pointer',
            fontFamily: 'inherit',
            letterSpacing: '0.5px',
          }}
        >
          📈 MỞ GIAO DIỆN FUTURES{futuresSim?.running ? ' ●' : ''}
        </button>
        {!isLiveAuto && btn('sim_hist', `LỊCH SỬ (${sim?.history.length ?? 0})`)}
        {btn('winrate', 'WIN-RATE AI')}
        {btn('llm', 'OLLAMA')}
      </div>
      <div style={{ flex: 1, overflow: 'auto', padding: tab === 'llm' ? 0 : '8px 10px' }}>
        {tab === 'binance' && (
          <BinanceBridgePanel
            binance={binance}
            sim={sim}
            onOpenFuturesSim={() => onOpenFuturesWorkspace?.()}
            onOpenFuturesLive={() => onOpenFuturesLive?.()}
          />
        )}
        {!isLiveAuto && tab === 'sim_hist' && <SimHistoryTable sim={sim} />}
        {tab === 'winrate' && <WinRatePanel stats={winrate} />}
        {tab === 'llm' && (
          <LocalLlmPanel info={info} latestResult={latestResult} tf={tf} />
        )}
      </div>
    </div>
  );
}

function BinanceBridgePanel({
  binance,
  sim,
  onOpenFuturesSim,
  onOpenFuturesLive,
}: {
  binance: BinanceState | null;
  sim: SimState | null;
  onOpenFuturesSim?: () => void;
  onOpenFuturesLive?: () => void;
}) {
  const [apiKey, setApiKey] = useState('');
  const [apiSecret, setApiSecret] = useState('');
  const [showKeyForm, setShowKeyForm] = useState(!binance?.configured);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  const cfg = binance?.config;
  const [accountMode, setAccountMode] = useState<'prediction' | 'futures_testnet' | 'futures_live'>(
    cfg?.account_mode ?? 'prediction'
  );
  const [runMode, setRunMode] = useState<'until_stop' | 'target'>(cfg?.run_mode ?? 'until_stop');
  const [symbol, setSymbol] = useState<string>(cfg?.symbol ?? 'SOLUSDT');
  const [marginUsd, setMarginUsd] = useState<number>(cfg?.margin_usd ?? 1);
  const [leverage, setLeverage] = useState<number>(cfg?.leverage ?? 3);
  const [slPct, setSlPct] = useState<number>(cfg?.sl_pct ?? 0.4);
  const [tpPct, setTpPct] = useState<number>(cfg?.tp_pct ?? 0.65);
  const [maxLoss, setMaxLoss] = useState<number>(cfg?.max_daily_loss_usd ?? 2.0);
  const [dailyTp, setDailyTp] = useState<number>(cfg?.daily_profit_target_usd ?? 3.0);
  const [floorUsd, setFloorUsd] = useState<number>(cfg?.min_balance_floor_usd ?? 5.0);
  const [useFloor, setUseFloor] = useState<boolean>((cfg?.use_balance_floor ?? 0) === 1);
  const [earlyTpEnabled, setEarlyTpEnabled] = useState<boolean>((cfg?.early_tp_enabled ?? 0) === 1);
  const [earlyTpPct, setEarlyTpPct] = useState<number>(cfg?.early_tp_pct ?? 50);
  const [skipLondon, setSkipLondon] = useState<boolean>((cfg?.skip_london_session ?? 1) === 1);
  const [useCooldown, setUseCooldown] = useState<boolean>((cfg?.use_loss_cooldown ?? 0) === 1);
  const [btcEnabled, setBtcEnabled] = useState<boolean>((cfg?.btc_enabled ?? 1) === 1);
  const [ethEnabled, setEthEnabled] = useState<boolean>((cfg?.eth_enabled ?? 0) === 1);
  const [ethMarginUsd, setEthMarginUsd] = useState<number>(cfg?.eth_margin_usd ?? 1);

  useEffect(() => {
    if (!cfg) return;
    setAccountMode(cfg.account_mode ?? (cfg.use_testnet === 1 ? 'futures_testnet' : 'prediction'));
    setRunMode(cfg.run_mode ?? 'until_stop');
    setSymbol(cfg.symbol);
    setMarginUsd(cfg.margin_usd);
    setLeverage(cfg.leverage);
    setSlPct(cfg.sl_pct);
    setTpPct(cfg.tp_pct);
    setMaxLoss(cfg.max_daily_loss_usd);
    setDailyTp(cfg.daily_profit_target_usd);
    setFloorUsd(cfg.min_balance_floor_usd ?? 5.0);
    setUseFloor((cfg.use_balance_floor ?? 0) === 1);
    setEarlyTpEnabled((cfg.early_tp_enabled ?? 0) === 1);
    setEarlyTpPct(cfg.early_tp_pct ?? 50);
    setSkipLondon((cfg.skip_london_session ?? 1) === 1);
    setUseCooldown((cfg.use_loss_cooldown ?? 0) === 1);
    setBtcEnabled((cfg.btc_enabled ?? 1) === 1);
    setEthEnabled((cfg.eth_enabled ?? 0) === 1);
    setEthMarginUsd(cfg.eth_margin_usd ?? 1);
  }, [
    cfg?.account_mode,
    cfg?.use_testnet,
    cfg?.run_mode,
    cfg?.symbol,
    cfg?.margin_usd,
    cfg?.leverage,
    cfg?.sl_pct,
    cfg?.tp_pct,
    cfg?.max_daily_loss_usd,
    cfg?.daily_profit_target_usd,
    cfg?.min_balance_floor_usd,
    cfg?.use_balance_floor,
    cfg?.early_tp_enabled,
    cfg?.early_tp_pct,
    cfg?.skip_london_session,
    cfg?.use_loss_cooldown,
    cfg?.btc_enabled,
    cfg?.eth_enabled,
    cfg?.eth_margin_usd,
  ]);

  const isPrediction = accountMode === 'prediction';
  const minNotionalMap: Record<string, number> = {
    SOLUSDT: 5,
    BNBUSDT: 5,
    ETHUSDT: 20,
    BTCUSDT: 100,
  };
  const minNotional = minNotionalMap[symbol] ?? 5;
  const curNotional = +(marginUsd * leverage).toFixed(2);
  const notionalOk = isPrediction ? marginUsd >= 1 : curNotional >= minNotional;

  const handleSaveKeys = async () => {
    setBusy(true);
    setNote(null);
    try {
      await updateBinanceConfig({ account_mode: accountMode });
      const r = await saveBinanceKeys(apiKey, apiSecret);
      if (r.ok) {
        setApiKey('');
        setApiSecret('');
        setShowKeyForm(false);
        setNote('✅ Đã lưu API Key vào .env local & đồng bộ ví Binance thành công!');
      } else {
        setNote(`⚠ ${r.error || 'Không kết nối được Binance API. Kiểm tra lại Key/Secret/IP.'}`);
      }
    } finally {
      setBusy(false);
    }
  };

  const handleSwitchAccountMode = async (mode: 'prediction' | 'futures_testnet' | 'futures_live') => {
    setAccountMode(mode);
    setBusy(true);
    setNote(null);
    try {
      const r = await updateBinanceConfig({ account_mode: mode });
      if (r.ok) {
        await syncBinanceAccount();
        setNote(
          mode === 'prediction'
            ? '✅ Đã chuyển sang Binance Prediction Trading (Dự Đoán) & đồng bộ ví!'
            : mode === 'futures_testnet'
              ? '✅ Đã chuyển sang Binance Futures Testnet!'
              : '✅ Đã chuyển sang Binance Futures Live!'
        );
      }
    } finally {
      setBusy(false);
    }
  };

  const handleToggleAsset = async (asset: 'btc' | 'eth', checked: boolean) => {
    const nextBtc = asset === 'btc' ? checked : btcEnabled;
    const nextEth = asset === 'eth' ? checked : ethEnabled;
    setBtcEnabled(nextBtc);
    setEthEnabled(nextEth);
    try {
      await updateBinanceConfig({
        btc_enabled: nextBtc,
        eth_enabled: nextEth,
        margin_usd: marginUsd,
        eth_margin_usd: ethMarginUsd,
      });
    } catch {
      // ignore transient error
    }
  };

  const handleSaveConfig = async () => {
    setBusy(true);
    setNote(null);
    try {
      const r = await updateBinanceConfig({
        account_mode: accountMode,
        use_testnet: accountMode === 'futures_testnet',
        run_mode: runMode,
        symbol,
        margin_usd: marginUsd,
        eth_margin_usd: ethMarginUsd,
        btc_enabled: btcEnabled,
        eth_enabled: ethEnabled,
        leverage,
        sl_pct: slPct,
        tp_pct: tpPct,
        max_daily_loss_usd: maxLoss,
        daily_profit_target_usd: dailyTp,
        min_balance_floor_usd: floorUsd,
        use_balance_floor: useFloor,
        early_tp_enabled: earlyTpEnabled,
        early_tp_pct: earlyTpPct,
        skip_london_session: skipLondon,
        use_loss_cooldown: useCooldown,
      });
      setNote(r.ok ? '✅ Đã lưu cấu hình điều khiển & đồng bộ ví!' : `⚠ ${r.error}`);
    } finally {
      setBusy(false);
    }
  };

  const handleToggleAuto = async () => {
    const next = !binance?.auto_enabled;
    if (next && isPrediction && !btcEnabled && !ethEnabled) {
      setNote('⚠ Hãy tích chọn ít nhất 1 cặp (BTC 5M hoặc ETH 5M) trước khi bật tự đánh!');
      return;
    }
    if (next && !notionalOk) {
      setNote(`⚠ Giá trị lệnh ($${curNotional}) chưa đủ mức tối thiểu sàn cho ${symbol} ($${minNotional}). Hãy tăng mức đặt hoặc chọn SOLUSDT/BNBUSDT!`);
      return;
    }
    if (next && accountMode !== 'futures_testnet') {
      const pairsLbl = [
        btcEnabled ? `BTC 5M ($${marginUsd})` : null,
        ethEnabled ? `ETH 5M ($${ethMarginUsd})` : null,
      ]
        .filter(Boolean)
        .join(' + ');
      const label = isPrediction
        ? `Binance Prediction (${pairsLbl})`
        : `Binance Live Futures (${symbol}, $${marginUsd} × ${leverage}x)`;
      if (!window.confirm(`XÁC NHẬN BẬT AURA v5 TỰ ĐÁNH TIỀN THẬT trên ${label}?`)) {
        return;
      }
    }
    setBusy(true);
    setNote(null);
    try {
      if (next) {
        // Auto-save current control settings before starting real-money auto-trading
        await updateBinanceConfig({
          account_mode: accountMode,
          use_testnet: accountMode === 'futures_testnet',
          run_mode: runMode,
          symbol,
          margin_usd: marginUsd,
          eth_margin_usd: ethMarginUsd,
          btc_enabled: btcEnabled,
          eth_enabled: ethEnabled,
          leverage,
          sl_pct: slPct,
          tp_pct: tpPct,
          max_daily_loss_usd: maxLoss,
          daily_profit_target_usd: dailyTp,
          min_balance_floor_usd: floorUsd,
          use_balance_floor: useFloor,
          early_tp_enabled: earlyTpEnabled,
          early_tp_pct: earlyTpPct,
          skip_london_session: skipLondon,
          use_loss_cooldown: useCooldown,
        });
      }
      const r = await toggleBinanceAuto(next);
      if (!r.ok) setNote(`⚠ ${r.error}`);
      else setNote(next ? '⚡ ĐÃ BẬT AURA TỰ ĐÁNH BINANCE! (Đã tự ẩn bảng giả lập)' : '⏸ Đã tạm dừng tự đánh Binance.');
    } finally {
      setBusy(false);
    }
  };

  const handleEmergency = async () => {
    if (!window.confirm('Đóng ngay mọi vị thế Binance đang mở và DỪNG KHẨN CẤP?')) return;
    setBusy(true);
    try {
      await emergencyStopBinance();
      setNote('🛑 Đã dừng khẩn cấp & đóng hết vị thế!');
    } finally {
      setBusy(false);
    }
  };

  const cardStyle: CSSProperties = {
    padding: '8px 10px',
    background: '#090c10',
    border: '1px solid var(--border-hi)',
    display: 'flex',
    flexDirection: 'column',
    gap: 6,
  };
  const inpStyle: CSSProperties = {
    width: '100%',
    background: '#040507',
    color: 'var(--txt-hi)',
    border: '1px solid var(--border-hi)',
    padding: '4px 7px',
    fontSize: 11.5,
    fontWeight: 600,
    fontFamily: 'inherit',
  };
  const stakePresets = [1, 2, 3, 5, 10];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10, fontSize: 11 }}>
      {/* CARD 1: TRẠNG THÁI VÍ & KẾT NỐI API */}
      <div
        style={{
          ...cardStyle,
          borderColor: binance?.auto_enabled
            ? 'var(--green)'
            : binance?.connected
              ? 'var(--amber)'
              : 'var(--border-hi)',
        }}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 6 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span
              style={{
                padding: '2px 7px',
                fontSize: 10,
                fontWeight: 800,
                background: binance?.auto_enabled ? '#002614' : binance?.connected ? '#261b00' : '#181818',
                color: binance?.auto_enabled ? 'var(--green)' : binance?.connected ? 'var(--amber-bright)' : 'var(--txt-dim)',
                border: `1px solid ${binance?.auto_enabled ? 'var(--green)' : binance?.connected ? 'var(--amber)' : 'var(--border-hi)'}`,
              }}
            >
              {binance?.auto_enabled
                ? '● ĐANG TỰ ĐÁNH'
                : binance?.connected
                  ? '● ĐÃ KẾT NỐI (TẠM TẮT)'
                  : '○ CHƯA GẮN API'}
            </span>
            <span style={{ color: 'var(--txt-dim)', fontSize: 10.5 }}>
              {accountMode === 'prediction'
                ? 'Môi trường: BINANCE PREDICTION (Dự Đoán)'
                : accountMode === 'futures_testnet'
                  ? 'Môi trường: FUTURES TESTNET (Thử)'
                  : 'Môi trường: FUTURES LIVE (Tiền thật)'}
            </span>
          </div>
          <div style={{ display: 'flex', gap: 5 }}>
            <button
              onClick={() => syncBinanceAccount()}
              style={{ background: 'transparent', color: 'var(--txt)', border: '1px solid var(--border-hi)', padding: '2px 8px', fontSize: 10, cursor: 'pointer', fontFamily: 'inherit' }}
            >
              ↻ CẬP NHẬT VÍ
            </button>
            <button
              onClick={() => setShowKeyForm((v) => !v)}
              style={{ background: 'rgba(255,176,0,0.12)', color: 'var(--amber-bright)', border: '1px solid var(--amber)', padding: '2px 8px', fontSize: 10, fontWeight: 700, cursor: 'pointer', fontFamily: 'inherit' }}
            >
              {showKeyForm ? 'ẨN KHUNG API' : '🔑 GẮN / ĐỔI API KEY'}
            </button>
          </div>
        </div>

        {/* Account Mode Switcher (Prediction Live + Futures Paper Sim + Live Futures LOCKED) */}
        <div style={{ display: 'grid', gridTemplateColumns: '1.2fr 1.2fr 1fr', gap: 5 }}>
          <button
            onClick={() => handleSwitchAccountMode('prediction')}
            disabled={busy}
            style={{
              padding: '5px 4px',
              background: accountMode === 'prediction' ? 'var(--amber)' : 'transparent',
              color: accountMode === 'prediction' ? '#000' : 'var(--txt-dim)',
              border: `1px solid ${accountMode === 'prediction' ? 'var(--amber)' : 'var(--border-hi)'}`,
              fontWeight: 800,
              fontSize: 10,
              cursor: 'pointer',
              fontFamily: 'inherit',
            }}
          >
            🎯 DỰ ĐOÁN (PREDICTION)
          </button>
          <button
            onClick={() => onOpenFuturesSim?.()}
            style={{
              padding: '5px 4px',
              background: 'rgba(56,189,248,0.16)',
              color: '#38bdf8',
              border: '1px solid #38bdf8',
              fontWeight: 800,
              fontSize: 10,
              cursor: 'pointer',
              fontFamily: 'inherit',
            }}
            title="Mở giả lập Futures 100% ảo cho BTC / ETH / BNB (không dùng API đánh thật)"
          >
            📈 FUTURES GIẢ LẬP
          </button>
          <button
            onClick={() => onOpenFuturesLive?.()}
            style={{
              padding: '5px 4px',
              background: 'rgba(255,48,48,0.16)',
              color: '#ff6b6b',
              border: '1px solid var(--red)',
              fontWeight: 800,
              fontSize: 10,
              cursor: 'pointer',
              fontFamily: 'inherit',
            }}
            title="Mở phòng giao dịch Binance Futures THẬT (Aura F Live API)"
          >
            💵 FUTURES THẬT
          </button>
        </div>

        {/* Live Wallet Numbers */}
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 8, paddingTop: 4, borderTop: '1px dashed var(--border)' }}>
          <div>
            <div style={{ fontSize: 9.5, color: 'var(--txt-dim)' }}>
              {isPrediction ? 'TỔNG VÍ DỰ ĐOÁN' : 'SỐ DƯ VÍ FUTURES'}
            </div>
            <div style={{ fontSize: 16, fontWeight: 800, color: 'var(--txt-hi)' }}>
              {binance?.connected ? `$${(binance.wallet_balance ?? 0).toFixed(2)}` : '—'}
            </div>
          </div>
          <div>
            <div style={{ fontSize: 9.5, color: 'var(--txt-dim)' }}>KHẢ DỤNG ĐẶT LỆNH</div>
            <div style={{ fontSize: 15, fontWeight: 700, color: 'var(--txt)' }}>
              {binance?.connected ? `$${(binance.available_balance ?? 0).toFixed(2)}` : '—'}
            </div>
          </div>
          <div style={{ textAlign: 'right' }}>
            <div style={{ fontSize: 9.5, color: 'var(--txt-dim)' }}>
              {isPrediction ? 'VỊ THẾ ĐANG CHẠY' : 'LỜI / LỖ 24H'}
            </div>
            <div style={{ fontSize: 15, fontWeight: 800, color: isPrediction ? 'var(--amber-bright)' : (binance?.daily_realized_pnl ?? 0) >= 0 ? 'var(--green)' : 'var(--red)' }}>
              {binance?.connected
                ? isPrediction
                  ? `$${(binance.prediction_portfolio?.total_current_value ?? 0).toFixed(2)}`
                  : `${binance.daily_realized_pnl >= 0 ? '+' : ''}$${binance.daily_realized_pnl.toFixed(2)}`
                : '—'}
            </div>
          </div>
        </div>

        {/* Prediction Wallet Breakdown & Live BTC 5m Market */}
        {isPrediction && binance?.connected && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4, paddingTop: 4, borderTop: '1px dashed var(--border)', fontSize: 10 }}>
            {binance.prediction_wallet?.walletAddress && (
              <div style={{ display: 'flex', justifyContent: 'space-between', color: 'var(--txt-dim)' }}>
                <span>Ví Prediction: <strong style={{ color: 'var(--txt)' }}>{binance.prediction_wallet.walletAddress.slice(0, 8)}...{binance.prediction_wallet.walletAddress.slice(-6)}</strong></span>
                <span>
                  {(binance.prediction_balances ?? []).map((b) => (
                    <span key={b.accountType} style={{ marginLeft: 8 }}>
                      {b.accountType}: <strong style={{ color: Number(b.availableBalanceDisplay) > 0 ? 'var(--green)' : 'var(--txt)' }}>${b.availableBalanceDisplay}</strong>
                    </span>
                  ))}
                </span>
              </div>
            )}
            {binance.active_prediction_pos && (
              <div style={{ padding: '5px 8px', background: 'rgba(0,255,127,0.08)', borderLeft: `3px solid ${binance.active_prediction_pos.side === 'UP' ? 'var(--green)' : 'var(--red)'}`, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span>
                  [BTC] Đang giữ: <strong style={{ color: binance.active_prediction_pos.side === 'UP' ? 'var(--green)' : 'var(--red)' }}>
                    {binance.active_prediction_pos.side}
                  </strong> · Cược ${binance.active_prediction_pos.stake_usd.toFixed(2)} ({binance.active_prediction_pos.shares} cp @ ${binance.active_prediction_pos.entry_price.toFixed(2)})
                </span>
                <strong style={{ color: binance.active_prediction_pos.current_pnl_usd >= 0 ? 'var(--green)' : 'var(--red)' }}>
                  Bán ngay: ${binance.active_prediction_pos.current_value_usd.toFixed(2)} ({binance.active_prediction_pos.current_pnl_usd >= 0 ? '+' : ''}${binance.active_prediction_pos.current_pnl_usd.toFixed(2)})
                </strong>
              </div>
            )}
            {binance.eth_active_pos && (
              <div style={{ padding: '5px 8px', background: 'rgba(96,165,250,0.10)', borderLeft: `3px solid ${binance.eth_active_pos.side === 'UP' ? 'var(--green)' : 'var(--red)'}`, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span>
                  [ETH] Đang giữ: <strong style={{ color: binance.eth_active_pos.side === 'UP' ? 'var(--green)' : 'var(--red)' }}>
                    {binance.eth_active_pos.side}
                  </strong> · Cược ${binance.eth_active_pos.stake_usd.toFixed(2)} ({binance.eth_active_pos.shares} cp @ ${binance.eth_active_pos.entry_price.toFixed(2)})
                </span>
                <strong style={{ color: binance.eth_active_pos.current_pnl_usd >= 0 ? 'var(--green)' : 'var(--red)' }}>
                  Bán ngay: ${binance.eth_active_pos.current_value_usd.toFixed(2)} ({binance.eth_active_pos.current_pnl_usd >= 0 ? '+' : ''}${binance.eth_active_pos.current_pnl_usd.toFixed(2)})
                </strong>
              </div>
            )}
            {btcEnabled && binance.prediction_market && (
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '4px 7px', background: 'rgba(255,176,0,0.08)', border: '1px solid rgba(255,176,0,0.35)' }}>
                <span style={{ color: 'var(--amber-bright)', fontWeight: 700 }}>
                  🎯 {binance.prediction_market.question || binance.prediction_market.slug}
                </span>
                <span style={{ display: 'flex', gap: 10, fontWeight: 800 }}>
                  <span style={{ color: 'var(--green)' }}>UP ${binance.prediction_market.up_price?.toFixed(2) ?? '—'}</span>
                  <span style={{ color: 'var(--red)' }}>DOWN ${binance.prediction_market.down_price?.toFixed(2) ?? '—'}</span>
                </span>
              </div>
            )}
            {ethEnabled && binance.eth_prediction_market && (
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '4px 7px', background: 'rgba(96,165,250,0.09)', border: '1px solid rgba(96,165,250,0.4)' }}>
                <span style={{ color: '#60a5fa', fontWeight: 700 }}>
                  Ξ {binance.eth_prediction_market.question || binance.eth_prediction_market.slug}
                </span>
                <span style={{ display: 'flex', gap: 10, fontWeight: 800 }}>
                  <span style={{ color: 'var(--green)' }}>UP ${binance.eth_prediction_market.up_price?.toFixed(2) ?? '—'}</span>
                  <span style={{ color: 'var(--red)' }}>DOWN ${binance.eth_prediction_market.down_price?.toFixed(2) ?? '—'}</span>
                </span>
              </div>
            )}
          </div>
        )}

        {/* LIVE AURA DECISION BANNER (TĂNG / GIẢM / KHÔNG CHỌN) */}
        {(() => {
          const liveSide = binance?.active_prediction_pos?.side
            ?? (binance?.open_position ? (binance.open_position.side === 'LONG' ? 'UP' : 'DOWN') : null);
          const isUp = liveSide === 'UP';
          const isDown = liveSide === 'DOWN';
          const badgeColor = isUp ? 'var(--green)' : isDown ? 'var(--red)' : 'var(--amber-bright)';
          const badgeBg = isUp ? 'rgba(0,255,127,0.12)' : isDown ? 'rgba(255,48,48,0.12)' : 'rgba(255,176,0,0.08)';
          const label = isUp
            ? '▲ AURA ĐANG ĐÁNH THẬT: TĂNG (UP)'
            : isDown
              ? '▼ AURA ĐANG ĐÁNH THẬT: GIẢM (DOWN)'
              : binance?.london_paused && binance?.auto_enabled
                ? '🛌 TỰ NGHỈ PHIÊN ANH/ÂU (13:00–18:59)'
                : binance?.real_cooldown_reason && binance?.auto_enabled
                  ? '🧯 CẦU CHÌ TIỀN THẬT ĐANG TẠM NGHỈ'
                  : binance?.auto_enabled
                    ? '⏸ AURA KHÔNG CHỌN (ĐANG CHỜ / BỎ QUA)'
                    : '⏸ TỰ ĐÁNH ĐANG TẮT (BẤM BẮT ĐẦU ĐỂ CHẠY)';
          const detail = isUp || isDown
            ? (binance?.orders?.[0]?.reason || 'Đang giữ lệnh thật trên Binance Prediction')
            : binance?.london_paused && binance?.auto_enabled
              ? 'Đang tự động nghỉ khung giờ Anh/London (13h–18h) để tránh quét thanh khoản 2 đầu. Tự chạy lại từ 19:00!'
              : binance?.real_cooldown_reason && binance?.auto_enabled
                ? binance.real_cooldown_reason
                : (sim?.wait_reason || 'Đang quét tín hiệu Hội Đồng 5 Bot & LightGBM...');
          const stratLbl = sim?.strategy_mode === 'sniper30s' ? 'SNIPER 30S' : 'v5 AN TOÀN';
          return (
            <div
              style={{
                padding: '7px 9px',
                background: badgeBg,
                border: `1px solid ${badgeColor}`,
                display: 'flex',
                flexDirection: 'column',
                gap: 3,
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                <span style={{ color: badgeColor, fontWeight: 800, fontSize: 12, letterSpacing: '0.4px' }}>
                  {label}
                </span>
                <span style={{ fontSize: 9.5, color: 'var(--txt-dim)', fontWeight: 700, padding: '1px 6px', border: '1px solid var(--border-hi)' }}>
                  CHIẾN LƯỢC: {stratLbl}
                </span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                <div style={{ fontSize: 10.5, color: 'var(--txt)' }}>
                  {detail}
                </div>
                {binance?.real_cooldown_reason && (
                  <button
                    onClick={async () => {
                      await dismissBinanceCooldown();
                      setNote('⚡ Đã tắt cầu chì ngay lập tức (sẽ tự bật lại nếu 2 lệnh mới thua liên tiếp).');
                    }}
                    style={{
                      padding: '3px 9px',
                      background: 'var(--amber)',
                      color: '#000',
                      border: 'none',
                      fontWeight: 800,
                      fontSize: 10,
                      cursor: 'pointer',
                      fontFamily: 'inherit',
                      whiteSpace: 'nowrap',
                    }}
                  >
                    ⚡ TẮT CẦU CHÌ NGAY
                  </button>
                )}
              </div>
            </div>
          );
        })()}

        {binance?.open_position && (
          <div style={{ padding: '5px 8px', background: 'rgba(255,255,255,0.04)', borderLeft: `3px solid ${binance.open_position.side === 'LONG' ? 'var(--green)' : 'var(--red)'}`, display: 'flex', justifyContent: 'space-between' }}>
            <span>
              Đang mở: <strong style={{ color: binance.open_position.side === 'LONG' ? 'var(--green)' : 'var(--red)' }}>
                {binance.open_position.side} {binance.open_position.symbol}
              </strong> ({binance.open_position.qty} @ ${binance.open_position.entry_price.toFixed(2)})
            </span>
            <strong style={{ color: binance.open_position.unrealized_pnl >= 0 ? 'var(--green)' : 'var(--red)' }}>
              {binance.open_position.unrealized_pnl >= 0 ? '+' : ''}${binance.open_position.unrealized_pnl.toFixed(3)}
            </strong>
          </div>
        )}

        {binance?.locked_reason && <div style={{ color: 'var(--amber-bright)', fontSize: 11 }}>🔒 {binance.locked_reason}</div>}
        {binance?.last_error && <div style={{ color: 'var(--red)', fontSize: 10.5, wordBreak: 'break-word' }}>⚠ {binance.last_error}</div>}

        {/* API Key Form */}
        {showKeyForm && (
          <div style={{ marginTop: 4, padding: '8px', background: '#050709', border: '1px solid var(--border-hi)', display: 'flex', flexDirection: 'column', gap: 6 }}>
            <input type="text" placeholder="Dán Binance API Key..." value={apiKey} onChange={(e) => setApiKey(e.target.value)} style={inpStyle} />
            <input type="password" placeholder="Dán Binance API Secret..." value={apiSecret} onChange={(e) => setApiSecret(e.target.value)} style={inpStyle} />
            <button
              onClick={handleSaveKeys}
              disabled={busy || !apiKey || !apiSecret}
              style={{ padding: '6px', background: 'var(--amber)', color: '#000', border: 'none', fontWeight: 800, fontSize: 11, cursor: busy ? 'wait' : 'pointer', fontFamily: 'inherit' }}
            >
              🔗 LƯU KEY VÀO MÁY &amp; KẾT NỐI VÍ
            </button>
          </div>
        )}
      </div>

      {/* CARD 2: CHẾ ĐỘ TỰ ĐÁNH & GIỚI HẠN MỖI LỆNH ($1 - $5 - $10) */}
      <div style={cardStyle}>
        <div style={{ fontSize: 10, color: 'var(--amber)', fontWeight: 700, letterSpacing: '0.6px' }}>
          1. CHẾ ĐỘ CHẠY &amp; GIỚI HẠN ĐẶT MỖI LỆNH
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6 }}>
          <button
            onClick={() => setRunMode('until_stop')}
            style={{
              padding: '6px',
              background: runMode === 'until_stop' ? 'rgba(0,255,127,0.16)' : 'transparent',
              color: runMode === 'until_stop' ? 'var(--green)' : 'var(--txt-dim)',
              border: `1px solid ${runMode === 'until_stop' ? 'var(--green)' : 'var(--border-hi)'}`,
              fontWeight: 700,
              fontSize: 10.5,
              cursor: 'pointer',
              fontFamily: 'inherit',
            }}
          >
            ♾️ TỰ ĐÁNH ĐẾN KHI DỪNG
          </button>
          <button
            onClick={() => setRunMode('target')}
            style={{
              padding: '6px',
              background: runMode === 'target' ? 'rgba(255,176,0,0.16)' : 'transparent',
              color: runMode === 'target' ? 'var(--amber-bright)' : 'var(--txt-dim)',
              border: `1px solid ${runMode === 'target' ? 'var(--amber)' : 'var(--border-hi)'}`,
              fontWeight: 700,
              fontSize: 10.5,
              cursor: 'pointer',
              fontFamily: 'inherit',
            }}
          >
            🎯 ĐỦ MỤC TIÊU LỜI TỰ DỪNG
          </button>
        </div>

        {/* Quick Stake Presets: Per-Asset Rows for BTC 5M & ETH 5M (Aura v5) */}
        {isPrediction ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            {/* Row 1: BTC 5M */}
            <div
              style={{
                display: 'flex',
                gap: 5,
                alignItems: 'center',
                padding: '5px 7px',
                background: btcEnabled ? 'rgba(255,176,0,0.07)' : 'rgba(255,255,255,0.02)',
                border: `1px solid ${btcEnabled ? 'rgba(255,176,0,0.45)' : 'var(--border)'}`,
                opacity: btcEnabled ? 1 : 0.6,
              }}
            >
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 5, cursor: 'pointer', minWidth: 78, fontWeight: 800, fontSize: 10.5, color: btcEnabled ? 'var(--amber-bright)' : 'var(--txt-dim)' }}>
                <input
                  type="checkbox"
                  checked={btcEnabled}
                  onChange={(e) => handleToggleAsset('btc', e.target.checked)}
                  style={{ accentColor: 'var(--amber)', cursor: 'pointer', margin: 0, width: 14, height: 14 }}
                />
                ₿ BTC 5M
              </label>
              {stakePresets.map((p) => (
                <button
                  key={`btc-${p}`}
                  onClick={() => setMarginUsd(p)}
                  disabled={!btcEnabled}
                  style={{
                    flex: 1,
                    padding: '3px 0',
                    background: marginUsd === p && btcEnabled ? 'var(--amber)' : 'transparent',
                    color: marginUsd === p && btcEnabled ? '#000' : 'var(--txt)',
                    border: `1px solid ${marginUsd === p && btcEnabled ? 'var(--amber)' : 'var(--border-hi)'}`,
                    fontWeight: 800,
                    fontSize: 10.5,
                    cursor: btcEnabled ? 'pointer' : 'not-allowed',
                    fontFamily: 'inherit',
                  }}
                >
                  ${p}
                </button>
              ))}
              <input
                type="number"
                min={1}
                step={0.5}
                value={marginUsd}
                disabled={!btcEnabled}
                onChange={(e) => setMarginUsd(Math.max(1, Number(e.target.value) || 1))}
                style={{ ...inpStyle, width: 58, padding: '3px 5px', fontSize: 11 }}
                title="Mức cược BTC 5M (USD)"
              />
            </div>

            {/* Row 2: ETH 5M */}
            <div
              style={{
                display: 'flex',
                gap: 5,
                alignItems: 'center',
                padding: '5px 7px',
                background: ethEnabled ? 'rgba(96,165,250,0.09)' : 'rgba(255,255,255,0.02)',
                border: `1px solid ${ethEnabled ? 'rgba(96,165,250,0.55)' : 'var(--border)'}`,
                opacity: ethEnabled ? 1 : 0.65,
              }}
            >
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 5, cursor: 'pointer', minWidth: 78, fontWeight: 800, fontSize: 10.5, color: ethEnabled ? '#60a5fa' : 'var(--txt-dim)' }}>
                <input
                  type="checkbox"
                  checked={ethEnabled}
                  onChange={(e) => handleToggleAsset('eth', e.target.checked)}
                  style={{ accentColor: '#60a5fa', cursor: 'pointer', margin: 0, width: 14, height: 14 }}
                />
                Ξ ETH 5M
              </label>
              {stakePresets.map((p) => (
                <button
                  key={`eth-${p}`}
                  onClick={() => setEthMarginUsd(p)}
                  disabled={!ethEnabled}
                  style={{
                    flex: 1,
                    padding: '3px 0',
                    background: ethMarginUsd === p && ethEnabled ? '#60a5fa' : 'transparent',
                    color: ethMarginUsd === p && ethEnabled ? '#000' : 'var(--txt)',
                    border: `1px solid ${ethMarginUsd === p && ethEnabled ? '#60a5fa' : 'var(--border-hi)'}`,
                    fontWeight: 800,
                    fontSize: 10.5,
                    cursor: ethEnabled ? 'pointer' : 'not-allowed',
                    fontFamily: 'inherit',
                  }}
                >
                  ${p}
                </button>
              ))}
              <input
                type="number"
                min={1}
                step={0.5}
                value={ethMarginUsd}
                disabled={!ethEnabled}
                onChange={(e) => setEthMarginUsd(Math.max(1, Number(e.target.value) || 1))}
                style={{ ...inpStyle, width: 58, padding: '3px 5px', fontSize: 11 }}
                title="Mức cược ETH 5M (USD)"
              />
            </div>
          </div>
        ) : (
          <div style={{ display: 'flex', gap: 5, alignItems: 'center' }}>
            <span style={{ fontSize: 10, color: 'var(--txt-dim)', whiteSpace: 'nowrap' }}>Mức đặt:</span>
            {stakePresets.map((p) => (
              <button
                key={p}
                onClick={() => setMarginUsd(p)}
                style={{
                  flex: 1,
                  padding: '4px 0',
                  background: marginUsd === p ? 'var(--amber)' : 'transparent',
                  color: marginUsd === p ? '#000' : 'var(--txt)',
                  border: `1px solid ${marginUsd === p ? 'var(--amber)' : 'var(--border-hi)'}`,
                  fontWeight: 800,
                  fontSize: 11,
                  cursor: 'pointer',
                  fontFamily: 'inherit',
                }}
              >
                ${p}
              </button>
            ))}
            <input
              type="number"
              min={1}
              step={0.5}
              value={marginUsd}
              onChange={(e) => setMarginUsd(Math.max(1, Number(e.target.value) || 1))}
              style={{ ...inpStyle, width: 64 }}
              title="Tự nhập số USD mỗi lệnh"
            />
          </div>
        )}

        {/* Early Take-Profit ("Chốt lời ngay không cần thắng thua") */}
        {isPrediction && (
          <div
            style={{
              padding: '7px 9px',
              background: earlyTpEnabled ? 'rgba(0,255,127,0.08)' : 'rgba(255,255,255,0.02)',
              border: `1px solid ${earlyTpEnabled ? 'var(--green)' : 'var(--border-hi)'}`,
              display: 'flex',
              flexDirection: 'column',
              gap: 6,
            }}
          >
            <label style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, cursor: 'pointer' }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontWeight: 800, color: earlyTpEnabled ? 'var(--green)' : 'var(--txt-hi)', fontSize: 11 }}>
                <input
                  type="checkbox"
                  checked={earlyTpEnabled}
                  onChange={(e) => setEarlyTpEnabled(e.target.checked)}
                  style={{ accentColor: 'var(--green)', cursor: 'pointer', margin: 0, width: 14, height: 14 }}
                />
                ⚡ Chốt lời ngay không cần thắng thua
              </span>
              <span style={{ fontSize: 10.5, fontWeight: 700, color: earlyTpEnabled ? 'var(--amber-bright)' : 'var(--txt-dim)' }}>
                Đặt ${marginUsd.toFixed(2)} → Đạt ${(marginUsd * (1 + earlyTpPct / 100)).toFixed(2)} bán ngay
              </span>
            </label>
            {earlyTpEnabled && (
              <div style={{ display: 'flex', gap: 5, alignItems: 'center' }}>
                <span style={{ fontSize: 9.5, color: 'var(--txt-dim)', whiteSpace: 'nowrap' }}>Mức chốt lời:</span>
                {[20, 35, 50, 80, 100].map((pct) => (
                  <button
                    key={pct}
                    onClick={() => setEarlyTpPct(pct)}
                    style={{
                      flex: 1,
                      padding: '3px 0',
                      background: earlyTpPct === pct ? 'var(--green)' : 'transparent',
                      color: earlyTpPct === pct ? '#000' : 'var(--txt)',
                      border: `1px solid ${earlyTpPct === pct ? 'var(--green)' : 'var(--border-hi)'}`,
                      fontWeight: 800,
                      fontSize: 10,
                      cursor: 'pointer',
                      fontFamily: 'inherit',
                    }}
                  >
                    +{pct}%
                  </button>
                ))}
                <input
                  type="number"
                  min={5}
                  max={500}
                  step={5}
                  value={earlyTpPct}
                  onChange={(e) => setEarlyTpPct(Math.max(5, Number(e.target.value) || 20))}
                  style={{ ...inpStyle, width: 58 }}
                  title="% lời so với tiền cược để bán ngay"
                />
              </div>
            )}
          </div>
        )}

        {/* Aura v4 Session & Price Shield */}
        {isPrediction && (
          <div
            style={{
              padding: '6px 9px',
              background: skipLondon ? 'rgba(56,189,248,0.08)' : 'rgba(255,255,255,0.02)',
              border: `1px solid ${skipLondon ? 'var(--blue)' : 'var(--border-hi)'}`,
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              flexWrap: 'wrap',
              gap: 6,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 5, cursor: 'pointer', fontWeight: 700, fontSize: 10.5, color: skipLondon ? 'var(--blue)' : 'var(--txt-dim)' }}>
                <input
                  type="checkbox"
                  checked={skipLondon}
                  onChange={(e) => setSkipLondon(e.target.checked)}
                  style={{ accentColor: 'var(--blue)', cursor: 'pointer', margin: 0, width: 13, height: 13 }}
                />
                🛌 Tự nghỉ phiên Anh/Âu (13h–18h)
              </label>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 5, cursor: 'pointer', fontWeight: 700, fontSize: 10.5, color: useCooldown ? 'var(--amber-bright)' : 'var(--txt-dim)' }}>
                <input
                  type="checkbox"
                  checked={useCooldown}
                  onChange={(e) => setUseCooldown(e.target.checked)}
                  style={{ accentColor: 'var(--amber)', cursor: 'pointer', margin: 0, width: 13, height: 13 }}
                />
                🧯 Cầu chì nghỉ 15p (2 thua)
              </label>
              {useCooldown && binance?.real_cooldown_reason && (
                <button
                  onClick={async () => {
                    await dismissBinanceCooldown();
                    setNote('⚡ Đã tắt cầu chì ngay lập tức (sẽ tự bật lại nếu 2 lệnh mới thua liên tiếp).');
                  }}
                  style={{
                    padding: '2px 7px',
                    background: 'rgba(255,176,0,0.18)',
                    color: 'var(--amber-bright)',
                    border: '1px solid var(--amber)',
                    fontWeight: 800,
                    fontSize: 9.5,
                    cursor: 'pointer',
                    fontFamily: 'inherit',
                  }}
                >
                  ⚡ Tắt nghỉ ngay
                </button>
              )}
            </div>
            <span style={{ fontSize: 9.5, color: 'var(--txt-dim)', fontWeight: 600 }}>
              Aura v4 · Dải giá $0.38–$0.62 · Đợi 30s · Bảo vệ 35s→12s cuối
            </span>
          </div>
        )}

        {!isPrediction && (
          <div style={{ display: 'grid', gridTemplateColumns: '1.2fr 0.8fr 1fr', gap: 6, alignItems: 'end' }}>
            <label style={{ fontSize: 9.5, color: 'var(--txt-dim)' }}>
              Cặp giao dịch Futures
              <select value={symbol} onChange={(e) => setSymbol(e.target.value)} style={inpStyle}>
                <option value="SOLUSDT">SOLUSDT (tối thiểu $5)</option>
                <option value="BNBUSDT">BNBUSDT (tối thiểu $5)</option>
                <option value="ETHUSDT">ETHUSDT (tối thiểu $20)</option>
                <option value="BTCUSDT">BTCUSDT (tối thiểu $100)</option>
              </select>
            </label>
            <label style={{ fontSize: 9.5, color: 'var(--txt-dim)' }}>
              Đòn bẩy (1–10x)
              <input type="number" min={1} max={10} value={leverage} onChange={(e) => setLeverage(Math.max(1, Math.min(10, Number(e.target.value) || 1)))} style={inpStyle} />
            </label>
            <div
              style={{
                padding: '4px 7px',
                border: `1px solid ${notionalOk ? 'var(--green)' : 'var(--red)'}`,
                background: notionalOk ? 'rgba(0,255,127,0.08)' : 'rgba(255,48,48,0.10)',
                fontSize: 10,
                color: notionalOk ? 'var(--green)' : 'var(--red)',
                fontWeight: 700,
                textAlign: 'center',
              }}
            >
              {notionalOk
                ? `✓ Vị thế $${curNotional} (Đạt)`
                : `⚠ $${curNotional} < Min $${minNotional}`}
            </div>
          </div>
        )}
      </div>

      {/* CARD 3: CẦU CHÌ BẢO VỆ VỐN $10 */}
      <div style={cardStyle}>
        <div style={{ fontSize: 10, color: 'var(--amber)', fontWeight: 700, letterSpacing: '0.6px' }}>
          2. CẦU CHÌ BẢO VỆ TÀI KHOẢN (BẮT BUỘC KHI CHẠY THẬT)
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: isPrediction ? 'repeat(3, 1fr)' : 'repeat(4, 1fr)', gap: 6 }}>
          <label style={{ fontSize: 9.5, color: useFloor ? 'var(--txt-hi)' : 'var(--txt-dim)' }}>
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, cursor: 'pointer', marginBottom: 2 }}>
              <input
                type="checkbox"
                checked={useFloor}
                onChange={(e) => setUseFloor(e.target.checked)}
                style={{ accentColor: 'var(--amber)', cursor: 'pointer', margin: 0 }}
              />
              Giữ ví tối thiểu ($)
            </span>
            <input
              type="number"
              min={0}
              step={0.5}
              disabled={!useFloor}
              value={floorUsd}
              onChange={(e) => setFloorUsd(Math.max(0, Number(e.target.value) || 0))}
              style={{ ...inpStyle, opacity: useFloor ? 1 : 0.45 }}
            />
          </label>
          <label style={{ fontSize: 9.5, color: 'var(--txt-dim)' }}>
            Cắt lỗ ngày ($)
            <input type="number" min={0.5} step={0.5} value={maxLoss} onChange={(e) => setMaxLoss(Math.max(0.5, Number(e.target.value) || 1))} style={inpStyle} />
          </label>
          {!isPrediction && (
            <label style={{ fontSize: 9.5, color: 'var(--txt-dim)' }}>
              Stop-Loss (%)
              <input type="number" min={0.1} step={0.05} value={slPct} onChange={(e) => setSlPct(Math.max(0.1, Number(e.target.value) || 0.4))} style={inpStyle} />
            </label>
          )}
          <label style={{ fontSize: 9.5, color: 'var(--txt-dim)' }}>
            {isPrediction || runMode === 'target' ? 'Chốt lời ngày ($)' : 'Take-Profit (%)'}
            {isPrediction || runMode === 'target' ? (
              <input type="number" min={0.5} step={0.5} value={dailyTp} onChange={(e) => setDailyTp(Math.max(0.5, Number(e.target.value) || 1.5))} style={inpStyle} />
            ) : (
              <input type="number" min={0.1} step={0.05} value={tpPct} onChange={(e) => setTpPct(Math.max(0.1, Number(e.target.value) || 0.65))} style={inpStyle} />
            )}
          </label>
        </div>
      </div>

      {/* MAIN ACTION BAR */}
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1.8fr 1fr', gap: 6 }}>
        <button
          onClick={handleSaveConfig}
          disabled={busy}
          style={{ padding: '8px 6px', background: 'transparent', color: 'var(--txt-hi)', border: '1px solid var(--border-hi)', fontWeight: 700, fontSize: 10.5, cursor: 'pointer', fontFamily: 'inherit' }}
        >
          💾 LƯU CÀI ĐẶT
        </button>
        <button
          onClick={handleToggleAuto}
          disabled={busy || !binance?.connected}
          style={{
            padding: '8px 10px',
            background: binance?.auto_enabled ? 'var(--red)' : 'var(--green)',
            color: binance?.auto_enabled ? '#fff' : '#000',
            border: 'none',
            fontWeight: 800,
            fontSize: 11.5,
            cursor: binance?.connected ? 'pointer' : 'not-allowed',
            opacity: binance?.connected ? 1 : 0.45,
            fontFamily: 'inherit',
          }}
        >
          {binance?.auto_enabled ? '⏸ DỪNG TỰ ĐÁNH' : '▶ BẮT ĐẦU TỰ ĐÁNH'}
        </button>
        <button
          onClick={handleEmergency}
          disabled={busy || !binance?.connected}
          style={{ padding: '8px 6px', background: '#2a0b0b', color: 'var(--red)', border: '1px solid var(--red)', fontWeight: 800, fontSize: 10.5, cursor: 'pointer', fontFamily: 'inherit' }}
        >
          🛑 ĐÓNG HẾT
        </button>
      </div>

      {note && <div style={{ fontSize: 11, color: 'var(--amber-bright)', fontWeight: 600 }}>{note}</div>}

      {/* Recent Binance Orders */}
      {binance && binance.orders.length > 0 && (
        <div style={{ overflowX: 'auto', borderTop: '1px dashed var(--border)', paddingTop: 6 }}>
          <table style={tableStyle}>
            <thead>
              <tr>
                <Th>GIỜ</Th>
                <Th>MÔI TRƯỜNG</Th>
                <Th>LỆNH</Th>
                <Th right>KL</Th>
                <Th>TRẠNG THÁI</Th>
              </tr>
            </thead>
            <tbody>
              {binance.orders.slice(0, 8).map((o) => (
                <tr key={o.id}>
                  <Td dim>{fmtTime(o.ts)}</Td>
                  <Td dim>{o.env}</Td>
                  <Td color={o.side.includes('LONG') ? 'var(--green)' : 'var(--red)'} bold>
                    {o.side} {o.symbol}
                  </Td>
                  <Td right>{o.qty}</Td>
                  <Td color={o.status === 'ERROR' ? 'var(--red)' : 'var(--green)'} wrap>
                    {o.status}{o.error ? `: ${o.error}` : ''}
                  </Td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function FuturesWorkspace({
  fs,
  fl,
  mode,
  lang,
  onChangeMode,
  onBackToPrediction,
}: {
  fs: FuturesSimState | null;
  fl: FuturesLiveState | null;
  mode: 'paper' | 'live';
  lang: Lang;
  onChangeMode: (m: 'paper' | 'live') => void;
  onBackToPrediction: () => void;
}) {
  const t = (k: string) => tr(lang, k);
  const futMode = mode;
  const setFutMode = onChangeMode;
  const [initBalStr, setInitBalStr] = useState<string>(String(fs?.initial_balance ?? 12));
  const [targetEqStr, setTargetEqStr] = useState<string>(String(fs?.target_equity_usd ?? 120));
  const [maxLossPct, setMaxLossPct] = useState<number>(fs?.max_loss_pct ?? 50);
  const [margin, setMargin] = useState<number>(fs?.config.margin_per_trade ?? 3);
  const [leverage, setLeverage] = useState<number>(fs?.config.leverage ?? 5);
  const [slPct, setSlPct] = useState<number>(fs?.config.sl_pct ?? 1.5);
  const [tpPct, setTpPct] = useState<number>(fs?.config.tp_pct ?? 4.0);
  const [trailAct, setTrailAct] = useState<number>(fs?.config.trail_activate_pct ?? 1.2);
  const [futTf, setFutTf] = useState<'1h' | '2h' | '3h' | '4h'>(fs?.config.timeframe ?? '4h');
  const [btcOn, setBtcOn] = useState<boolean>((fs?.config.btc_enabled ?? 1) === 1);
  const [ethOn, setEthOn] = useState<boolean>((fs?.config.eth_enabled ?? 1) === 1);
  const [bnbOn, setBnbOn] = useState<boolean>((fs?.config.bnb_enabled ?? 1) === 1);
  const [solOn, setSolOn] = useState<boolean>((fs?.config.sol_enabled ?? 1) === 1);
  const [xrpOn, setXrpOn] = useState<boolean>((fs?.config.xrp_enabled ?? 1) === 1);
  const [dogeOn, setDogeOn] = useState<boolean>((fs?.config.doge_enabled ?? 0) === 1);
  const [adaOn, setAdaOn] = useState<boolean>((fs?.config.ada_enabled ?? 0) === 1);
  const [nearOn, setNearOn] = useState<boolean>((fs?.config.near_enabled ?? 1) === 1);
  const [suiOn, setSuiOn] = useState<boolean>((fs?.config.sui_enabled ?? 1) === 1);
  const [linkOn, setLinkOn] = useState<boolean>((fs?.config.link_enabled ?? 1) === 1);
  const [avaxOn, setAvaxOn] = useState<boolean>((fs?.config.avax_enabled ?? 1) === 1);
  const [uniOn, setUniOn] = useState<boolean>((fs?.config.uni_enabled ?? 1) === 1);
  const [extraOn, setExtraOn] = useState<Record<string, boolean>>({
    LTCUSDT: (fs?.config.ltc_enabled ?? 1) === 1,
    DOTUSDT: (fs?.config.dot_enabled ?? 1) === 1,
    ATOMUSDT: (fs?.config.atom_enabled ?? 1) === 1,
    ETCUSDT: (fs?.config.etc_enabled ?? 1) === 1,
    FILUSDT: (fs?.config.fil_enabled ?? 1) === 1,
    ALGOUSDT: (fs?.config.algo_enabled ?? 1) === 1,
    AAVEUSDT: (fs?.config.aave_enabled ?? 1) === 1,
    BCHUSDT: (fs?.config.bch_enabled ?? 1) === 1,
    TRXUSDT: (fs?.config.trx_enabled ?? 1) === 1,
  });
  const [autopilotOn, setAutopilotOn] = useState<boolean>((fs?.config.autopilot_enabled ?? 0) === 1);
  const [chartSym, setChartSym] = useState<string>('BNBUSDT');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const hydratedModeRef = useRef<string | null>(null);

  const initBal = Math.max(1, Number(initBalStr) || 1);
  const targetEq = Math.max(2, Number(targetEqStr) || 2);

  // Hydrate inputs ONCE per mode (paper vs live) so each mode has 100% independent settings and typing never snaps back!
  useEffect(() => {
    if (hydratedModeRef.current === futMode) return;
    if (futMode === 'live') {
      const lc = fl?.config;
      if (!lc) return;
      hydratedModeRef.current = 'live';
      setTargetEqStr(String(lc.target_equity_usd));
      setMaxLossPct(lc.max_loss_pct);
      setMargin(lc.margin_per_trade);
      setLeverage(lc.leverage);
      setSlPct(lc.sl_pct);
      setTpPct(lc.tp_pct);
      setTrailAct(lc.trail_activate_pct);
      if (lc.timeframe) setFutTf(lc.timeframe);
      setBtcOn(lc.btc_enabled === 1);
      setEthOn(lc.eth_enabled === 1);
      setBnbOn(lc.bnb_enabled === 1);
      setSolOn((lc.sol_enabled ?? 1) === 1);
      setXrpOn((lc.xrp_enabled ?? 1) === 1);
      setDogeOn((lc.doge_enabled ?? 1) === 1);
      setAdaOn((lc.ada_enabled ?? 1) === 1);
      setNearOn((lc.near_enabled ?? 1) === 1);
      setSuiOn((lc.sui_enabled ?? 1) === 1);
      setLinkOn((lc.link_enabled ?? 1) === 1);
      setAvaxOn((lc.avax_enabled ?? 1) === 1);
      setUniOn((lc.uni_enabled ?? 1) === 1);
      setExtraOn({
        LTCUSDT: (lc.ltc_enabled ?? 1) === 1,
        DOTUSDT: (lc.dot_enabled ?? 1) === 1,
        ATOMUSDT: (lc.atom_enabled ?? 1) === 1,
        ETCUSDT: (lc.etc_enabled ?? 1) === 1,
        FILUSDT: (lc.fil_enabled ?? 1) === 1,
        ALGOUSDT: (lc.algo_enabled ?? 1) === 1,
        AAVEUSDT: (lc.aave_enabled ?? 1) === 1,
        BCHUSDT: (lc.bch_enabled ?? 1) === 1,
        TRXUSDT: (lc.trx_enabled ?? 1) === 1,
      });
      setAutopilotOn((lc.autopilot_enabled ?? 0) === 1);
    } else {
      if (!fs) return;
      hydratedModeRef.current = 'paper';
      setInitBalStr(String(fs.initial_balance));
      setTargetEqStr(String(fs.target_equity_usd));
      setMaxLossPct(fs.max_loss_pct);
      setMargin(fs.config.margin_per_trade);
      setLeverage(fs.config.leverage);
      setSlPct(fs.config.sl_pct);
      setTpPct(fs.config.tp_pct);
      setTrailAct(fs.config.trail_activate_pct);
      if (fs.config.timeframe) setFutTf(fs.config.timeframe);
      setBtcOn(fs.config.btc_enabled === 1);
      setEthOn(fs.config.eth_enabled === 1);
      setBnbOn(fs.config.bnb_enabled === 1);
      setSolOn((fs.config.sol_enabled ?? 1) === 1);
      setXrpOn((fs.config.xrp_enabled ?? 1) === 1);
      setDogeOn((fs.config.doge_enabled ?? 0) === 1);
      setAdaOn((fs.config.ada_enabled ?? 0) === 1);
      setNearOn((fs.config.near_enabled ?? 1) === 1);
      setSuiOn((fs.config.sui_enabled ?? 1) === 1);
      setLinkOn((fs.config.link_enabled ?? 1) === 1);
      setAvaxOn((fs.config.avax_enabled ?? 1) === 1);
      setUniOn((fs.config.uni_enabled ?? 1) === 1);
      setAutopilotOn((fs.config.autopilot_enabled ?? 0) === 1);
    }
  }, [futMode, fs, fl?.config]);

  const saveActiveFutConfig = (payload: Record<string, unknown>) =>
    futMode === 'live' ? updateFuturesLiveConfig(payload) : updateFuturesSimConfig(payload);

  const inpStyle: CSSProperties = {
    width: '100%',
    background: '#040507',
    color: 'var(--txt-hi)',
    border: '1px solid var(--border-hi)',
    padding: '5px 7px',
    fontSize: 12,
    fontWeight: 700,
    fontFamily: 'inherit',
    marginTop: 2,
  };

  const handleSave = async () => {
    setBusy(true);
    setMsg(null);
    try {
      const balChanged = futMode === 'paper' && fs && Math.abs(initBal - fs.initial_balance) > 0.001;
      if (balChanged) {
        await resetFuturesSim(initBal, targetEq, maxLossPct);
      }
      const r = await saveActiveFutConfig({
        target_equity_usd: targetEq,
        max_loss_pct: maxLossPct,
        margin_per_trade: margin,
        leverage,
        timeframe: futTf,
        sl_pct: slPct,
        tp_pct: tpPct,
        trail_activate_pct: trailAct,
        btc_enabled: btcOn,
        eth_enabled: ethOn,
        bnb_enabled: bnbOn,
        sol_enabled: solOn,
        xrp_enabled: xrpOn,
        doge_enabled: dogeOn,
        ada_enabled: adaOn,
        near_enabled: nearOn,
        sui_enabled: suiOn,
        link_enabled: linkOn,
        avax_enabled: avaxOn,
        uni_enabled: uniOn,
        autopilot_enabled: autopilotOn,
      });
      setMsg(
        r.ok
          ? futMode === 'live'
            ? `${t('msgSavedLive')} ($${margin} × ${leverage}x · KPI $${targetEq} · SL ${slPct}% / TP ${tpPct}%)`
            : balChanged
              ? `${t('msgSavedPaper')} ($${initBal.toFixed(2)} → KPI $${targetEq.toFixed(0)})`
              : t('msgSavedPaper')
          : `⚠ ${r.error}`,
      );
    } finally {
      setBusy(false);
    }
  };

  const handleToggle = async () => {
    const next = !fs?.running;
    setBusy(true);
    setMsg(null);
    try {
      if (next) {
        await updateFuturesSimConfig({
          target_equity_usd: targetEq,
          max_loss_pct: maxLossPct,
          margin_per_trade: margin,
          leverage,
          sl_pct: slPct,
          tp_pct: tpPct,
          trail_activate_pct: trailAct,
          btc_enabled: btcOn,
          eth_enabled: ethOn,
          bnb_enabled: bnbOn,
        });
      }
      const r = await toggleFuturesSim(next);
      setMsg(
        r.ok
          ? next
            ? t('msgPaperStarted')
            : t('msgPaperPaused')
          : `⚠ ${r.error}`,
      );
    } finally {
      setBusy(false);
    }
  };

  const handleReset = async () => {
    setBusy(true);
    setMsg(null);
    try {
      const r = await resetFuturesSim(initBal, targetEq, maxLossPct);
      setMsg(r.ok ? `✅ Đã đặt tổng tài sản ảo = $${initBal.toFixed(2)} (KPI $${targetEq.toFixed(0)} · Dừng lỗ ${maxLossPct}%)!` : `⚠ ${r.error}`);
    } finally {
      setBusy(false);
    }
  };

  const eq = fs?.equity ?? initBal;
  const floorEq = fs?.floor_equity_usd ?? initBal * (1 - maxLossPct / 100);
  const kpiSpan = Math.max(1, targetEq - initBal);
  const kpiProg = Math.max(0, Math.min(100, ((eq - initBal) / kpiSpan) * 100));
  const curNotional = +(margin * leverage).toFixed(2);
  const futSymbols = [
    'BTCUSDT', 'ETHUSDT', 'BNBUSDT', 'SOLUSDT', 'XRPUSDT', 'DOGEUSDT', 'ADAUSDT',
    'NEARUSDT', 'SUIUSDT', 'LINKUSDT', 'AVAXUSDT', 'UNIUSDT',
    'LTCUSDT', 'DOTUSDT', 'ATOMUSDT', 'ETCUSDT', 'FILUSDT', 'ALGOUSDT',
    'AAVEUSDT', 'BCHUSDT', 'TRXUSDT',
  ] as const;
  type FutSym = (typeof futSymbols)[number];
  const futuresMinNotional: Record<string, number> = {
    BTCUSDT: fl?.symbol_limits?.BTCUSDT?.min_notional ?? 100,
    ETHUSDT: fl?.symbol_limits?.ETHUSDT?.min_notional ?? 20,
    LINKUSDT: fl?.symbol_limits?.LINKUSDT?.min_notional ?? 20,
  };
  for (const s of futSymbols) {
    if (futuresMinNotional[s] == null) {
      futuresMinNotional[s] = fl?.symbol_limits?.[s]?.min_notional ?? 5;
    }
  }
  const fmtFutPx = (sym: string, px?: number | null) => {
    if (px == null) return '—';
    if (sym === 'BTCUSDT') return `$${px.toFixed(1)}`;
    if (px < 2) return `$${px.toFixed(4)}`;
    return `$${px.toFixed(2)}`;
  };
  const selectedAsset = fs?.assets.find((x) => x.symbol === chartSym) ?? null;

  return (
    <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column', gap: 8, padding: '8px 10px', overflow: 'auto' }}>
      {/* TOP DEDICATED FUTURES HEADER STRIP WITH PAPER / LIVE MODE SWITCHER */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 10,
          padding: '8px 12px',
          background:
            futMode === 'live'
              ? 'linear-gradient(90deg, rgba(255,48,48,0.18), rgba(9,12,16,0.95))'
              : 'linear-gradient(90deg, rgba(14,165,233,0.16), rgba(9,12,16,0.95))',
          border: `1px solid ${futMode === 'live' ? 'var(--red)' : '#38bdf8'}`,
          flexWrap: 'wrap',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <span style={{ fontSize: 13, fontWeight: 800, color: futMode === 'live' ? '#ff6b6b' : '#38bdf8', letterSpacing: '0.8px' }}>
            📈 {futMode === 'live' ? t('headerLiveTitle') : t('headerPaperTitle')}
          </span>
          <div style={{ display: 'inline-flex', gap: 4 }}>
            <button
              onClick={() => setFutMode('paper')}
              style={{
                padding: '3px 10px',
                background: futMode === 'paper' ? '#38bdf8' : 'transparent',
                color: futMode === 'paper' ? '#000' : 'var(--txt-dim)',
                border: '1px solid #38bdf8',
                fontSize: 10,
                fontWeight: 800,
                cursor: 'pointer',
                fontFamily: 'inherit',
              }}
            >
              🧪 {t('btnPaperShort')} (${(fs?.equity ?? 12).toFixed(2)})
            </button>
            <button
              onClick={() => {
                setFutMode('live');
                syncFuturesLive().catch(() => {});
              }}
              style={{
                padding: '3px 10px',
                background: futMode === 'live' ? 'var(--red)' : 'rgba(255,48,48,0.12)',
                color: futMode === 'live' ? '#fff' : '#ff6b6b',
                border: '1px solid var(--red)',
                fontSize: 10,
                fontWeight: 800,
                cursor: 'pointer',
                fontFamily: 'inherit',
              }}
            >
              💵 {t('btnLiveShort')}{fl?.auto_enabled ? ' ●' : ''} (${(fl?.wallet_balance ?? 0).toFixed(2)})
            </button>
          </div>
          {futMode === 'live' && (
            <span
              style={{
                padding: '2px 8px',
                fontSize: 10,
                fontWeight: 800,
                background: fl?.enable_futures_api ? 'rgba(0,230,118,0.14)' : 'rgba(255,176,0,0.14)',
                color: fl?.enable_futures_api ? 'var(--green)' : 'var(--amber-bright)',
                border: `1px solid ${fl?.enable_futures_api ? 'var(--green)' : 'var(--amber)'}`,
              }}
            >
              {fl?.enable_futures_api ? t('apiFuturesOk') : t('apiFuturesMissing')}
            </span>
          )}
        </div>
        <button
          onClick={onBackToPrediction}
          style={{
            padding: '4px 10px',
            background: 'transparent',
            color: 'var(--amber-bright)',
            border: '1px solid var(--amber)',
            fontSize: 10.5,
            fontWeight: 700,
            cursor: 'pointer',
            fontFamily: 'inherit',
          }}
        >
          {t('backToPrediction')}
        </button>
      </div>

      {/* EXPERIMENTAL TEST BUILD & BACKTEST VERIFICATION DISCLAIMER BANNER */}
      <div
        style={{
          padding: '7px 12px',
          background: 'rgba(245,158,11,0.10)',
          border: '1px solid rgba(245,158,11,0.55)',
          color: '#fde68a',
          fontSize: 11,
          lineHeight: 1.45,
          display: 'flex',
          alignItems: 'center',
          gap: 8,
          flexWrap: 'wrap',
        }}
      >
        <strong style={{ color: 'var(--amber-bright)' }}>{t('disclaimerTitle')}</strong>
        <span>{t('disclaimerBody')}</span>
      </div>

      {/* AUTO-STOP ALERT BANNER (strictly scoped to active mode: Paper OR Live) */}
      {(() => {
        const activeStop = futMode === 'live' ? fl?.stop_reason : fs?.stop_reason;
        if (!activeStop) return null;
        return (
          <div
            style={{
              padding: '9px 12px',
              background: activeStop.includes('KPI') ? 'rgba(0,255,127,0.16)' : 'rgba(255,48,48,0.16)',
              border: `2px solid ${activeStop.includes('KPI') ? 'var(--green)' : 'var(--red)'}`,
              color: activeStop.includes('KPI') ? 'var(--green)' : 'var(--red)',
              fontWeight: 800,
              fontSize: 12.5,
            }}
          >
            {activeStop}
          </div>
        );
      })()}

      {/* DEDICATED 3-COLUMN FUTURES TERMINAL GRID */}
      <div style={{ display: 'grid', gridTemplateColumns: '340px 1.35fr 1fr', gap: 10, flex: 1, minHeight: 0, alignItems: 'start' }}>
        {/* COLUMN 1 (LEFT): LIVE OR PAPER CONTROL PANEL + KPI PROGRESS + FULL SETTINGS */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {futMode === 'live' ? (
            <Panel title={t('panelLiveCtrl')}>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 10 }}>
                  <span style={{ color: fl?.connected ? 'var(--green)' : 'var(--red)', fontWeight: 800 }}>
                    {fl?.connected ? `${t('apiConnected')} (${fl.api_key_masked})` : t('apiDisconnected')}
                  </span>
                  <button
                    onClick={() => syncFuturesLive()}
                    style={{ padding: '2px 7px', background: 'transparent', color: 'var(--txt)', border: '1px solid var(--border-hi)', fontSize: 9.5, fontWeight: 700, cursor: 'pointer', fontFamily: 'inherit' }}
                  >
                    {t('syncWallet')}
                  </button>
                </div>

                {!fl?.enable_futures_api && (
                  <div style={{ padding: '6px 8px', background: 'rgba(255,176,0,0.12)', border: '1px solid var(--amber)', color: 'var(--amber-bright)', fontSize: 10, lineHeight: 1.45 }}>
                    ⚠ {t('enableFuturesWarn')}
                  </div>
                )}

                <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
                  <div style={{ padding: '7px 9px', background: '#05070a', border: '1px solid var(--border-hi)' }}>
                    <div style={{ fontSize: 9.5, color: 'var(--txt-dim)' }}>{t('liveWalletLabel')}</div>
                    <div style={{ fontSize: 20, fontWeight: 800, color: 'var(--txt-hi)' }}>
                      ${(fl?.wallet_balance ?? 0).toFixed(2)}
                    </div>
                    <div style={{ fontSize: 10, color: 'var(--txt-dim)' }}>
                      {t('availableLabel')}: <strong style={{ color: 'var(--green)' }}>${(fl?.available_balance ?? 0).toFixed(2)}</strong>
                    </div>
                  </div>
                  <div style={{ padding: '7px 9px', background: '#05070a', border: '1px solid var(--border-hi)' }}>
                    <div style={{ fontSize: 9.5, color: 'var(--txt-dim)' }}>{t('unrealizedPnlLabel')}</div>
                    <div style={{ fontSize: 20, fontWeight: 800, color: (fl?.unrealized_pnl ?? 0) >= 0 ? 'var(--green)' : 'var(--red)' }}>
                      {(fl?.unrealized_pnl ?? 0) >= 0 ? '+' : ''}${(fl?.unrealized_pnl ?? 0).toFixed(2)}
                    </div>
                    <div style={{ fontSize: 10, color: 'var(--txt-dim)' }}>
                      {t('exchangeAlgoLabel')}: <strong>{fl?.open_algo_orders.length ?? 0}</strong>
                    </div>
                  </div>
                </div>

                <div style={{ padding: '5px 8px', background: 'rgba(0,230,118,0.08)', border: '1px solid rgba(0,230,118,0.35)', fontSize: 10, color: 'var(--green)' }}>
                  {t('serverProtectionNote')}
                </div>

                <button
                  onClick={async () => {
                    const next = !fl?.auto_enabled;
                    if (next && !window.confirm(`${t('confirmStartLive')}\n($${margin} × ${leverage}x · ${futTf.toUpperCase()} · SL ${slPct}% / TP ${tpPct}%)`)) return;
                    setBusy(true);
                    setMsg(null);
                    try {
                      const r = await toggleFuturesLive(next);
                      setMsg(r.ok ? (next ? t('msgLiveStarted') : t('msgLivePaused')) : `⚠ ${r.error}`);
                    } finally {
                      setBusy(false);
                    }
                  }}
                  disabled={busy}
                  style={{
                    width: '100%',
                    padding: '10px',
                    background: fl?.auto_enabled ? '#331a00' : 'var(--red)',
                    color: fl?.auto_enabled ? 'var(--amber-bright)' : '#fff',
                    border: `2px solid ${fl?.auto_enabled ? 'var(--amber)' : 'var(--red)'}`,
                    fontWeight: 900,
                    fontSize: 12,
                    cursor: 'pointer',
                    fontFamily: 'inherit',
                  }}
                >
                  {fl?.auto_enabled ? t('btnPauseLive') : t('btnStartLive')}
                </button>

                <button
                  onClick={async () => {
                    if (!window.confirm(t('confirmEmergency'))) return;
                    setBusy(true);
                    try {
                      await emergencyStopFuturesLive();
                      setMsg(t('msgEmergencyDone'));
                    } finally {
                      setBusy(false);
                    }
                  }}
                  disabled={busy}
                  style={{
                    width: '100%',
                    padding: '6px',
                    background: '#2a0b0b',
                    color: 'var(--red)',
                    border: '1px solid var(--red)',
                    fontWeight: 800,
                    fontSize: 10.5,
                    cursor: 'pointer',
                    fontFamily: 'inherit',
                  }}
                >
                  {t('btnEmergencyStop')}
                </button>

                {fl?.stop_reason && <div style={{ fontSize: 10.5, color: 'var(--amber-bright)', fontWeight: 700 }}>{fl.stop_reason}</div>}
                {fl?.last_error && <div style={{ fontSize: 10.5, color: 'var(--red)' }}>⚠ {fl.last_error}</div>}
                {msg && <div style={{ fontSize: 10.5, color: 'var(--amber-bright)', fontWeight: 700 }}>{msg}</div>}
              </div>
            </Panel>
          ) : (
          <Panel title={t('panelPaperCtrl')}>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              <button
                onClick={handleToggle}
                disabled={busy}
                style={{
                  width: '100%',
                  padding: '11px 10px',
                  background: fs?.running ? '#331a00' : 'var(--green)',
                  color: fs?.running ? 'var(--amber-bright)' : '#000',
                  border: `2px solid ${fs?.running ? 'var(--amber)' : 'var(--green)'}`,
                  fontWeight: 900,
                  fontSize: 12.5,
                  cursor: 'pointer',
                  fontFamily: 'inherit',
                  letterSpacing: '0.5px',
                }}
              >
                {fs?.running ? t('btnPausePaper') : t('btnStartPaper')}
              </button>

              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6, padding: '5px 8px', background: '#05070a', border: '1px solid var(--border-hi)' }}>
                <span style={{ fontSize: 10, color: 'var(--txt-dim)', fontWeight: 700 }}>{t('tfLabel')}</span>
                <div style={{ display: 'flex', gap: 4 }}>
                  {(['1h', '2h', '3h', '4h'] as const).map((tfOpt) => (
                    <button
                      key={`left-tf-${tfOpt}`}
                      onClick={() => {
                        setFutTf(tfOpt);
                        updateFuturesSimConfig({ timeframe: tfOpt }).catch(() => {});
                      }}
                      style={{
                        padding: '3px 10px',
                        background: futTf === tfOpt ? 'var(--amber)' : 'transparent',
                        color: futTf === tfOpt ? '#000' : 'var(--txt)',
                        border: `1px solid ${futTf === tfOpt ? 'var(--amber)' : 'var(--border-hi)'}`,
                        fontWeight: 800,
                        fontSize: 10.5,
                        cursor: 'pointer',
                        fontFamily: 'inherit',
                      }}
                    >
                      {tfOpt.toUpperCase()}
                    </button>
                  ))}
                </div>
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8, paddingTop: 4 }}>
                <div style={{ padding: '7px 9px', background: '#05070a', border: '1px solid var(--border-hi)' }}>
                  <div style={{ fontSize: 9.5, color: 'var(--txt-dim)' }}>{t('paperEquityLabel')}</div>
                  <div style={{ fontSize: 20, fontWeight: 800, color: eq >= initBal ? 'var(--green)' : 'var(--red)' }}>
                    ${eq.toFixed(2)}
                  </div>
                  <div style={{ fontSize: 10, color: (fs?.roi_pct ?? 0) >= 0 ? 'var(--green)' : 'var(--red)', fontWeight: 700 }}>
                    {(fs?.roi_pct ?? 0) >= 0 ? '+' : ''}{(fs?.roi_pct ?? 0).toFixed(1)}% · {t('availableLabel')} ${(fs?.balance ?? 0).toFixed(2)}
                  </div>
                </div>
                <div style={{ padding: '7px 9px', background: '#05070a', border: '1px solid var(--border-hi)' }}>
                  <div style={{ fontSize: 9.5, color: 'var(--txt-dim)' }}>{t('winRateLabel')}</div>
                  <div style={{ fontSize: 20, fontWeight: 800, color: 'var(--txt-hi)' }}>
                    {fs?.win_rate_pct != null ? `${fs.win_rate_pct}%` : '—'}
                  </div>
                  <div style={{ fontSize: 10, color: 'var(--txt-dim)' }}>
                    {fs?.wins ?? 0} {t('winsWord')} / {fs?.losses ?? 0} {t('lossesWord')}
                  </div>
                </div>
              </div>

              {/* KPI & LOSS BAR */}
              <div style={{ padding: '7px 9px', background: '#05070a', border: '1px solid var(--border-hi)', display: 'flex', flexDirection: 'column', gap: 5 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10.5 }}>
                  <span style={{ color: 'var(--amber-bright)', fontWeight: 700 }}>{t('kpiTargetShort')}: ${targetEq.toFixed(0)}</span>
                  <span style={{ color: 'var(--red)', fontWeight: 700 }}>{t('maxLossShort')} {maxLossPct}%: ${floorEq.toFixed(2)}</span>
                </div>
                <div style={{ height: 8, background: '#151a22', borderRadius: 2, overflow: 'hidden' }}>
                  <div style={{ width: `${kpiProg}%`, height: '100%', background: 'linear-gradient(90deg, #38bdf8, #00e676)' }} />
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 9.5, color: 'var(--txt-dim)' }}>
                  <span>{t('initialCapLabel')}: ${initBal}</span>
                  <span>{t('kpiProgressLabel')}: {kpiProg.toFixed(1)}%</span>
                </div>
              </div>

              {msg && <div style={{ fontSize: 11, color: 'var(--amber-bright)', fontWeight: 700 }}>{msg}</div>}
            </div>
          </Panel>
          )}

          <Panel title={futMode === 'live' ? t('panelSettingsLive') : t('panelSettingsPaper')}>
            {/* AUTOPILOT KPI MISSION MODE CARD (v7.1) */}
            {(() => {
              const apStat = futMode === 'live' ? fl?.autopilot_status : fs?.autopilot_status;
              const dynMargin = apStat?.dynamic_margin_usd ?? Math.max(2, +(eq * 0.15).toFixed(2));
              const pLong = apStat?.paused_long_min ?? 0;
              const pShort = apStat?.paused_short_min ?? 0;
              return (
                <div
                  style={{
                    marginBottom: 10,
                    padding: '9px 10px',
                    borderRadius: 6,
                    border: autopilotOn ? '1.5px solid #a855f7' : '1px solid var(--border-hi)',
                    background: autopilotOn ? 'rgba(168,85,247,0.14)' : 'rgba(255,255,255,0.02)',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 6,
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                    <div>
                      <div style={{ fontSize: 11, fontWeight: 900, color: autopilotOn ? '#d8b4fe' : 'var(--txt-hi)' }}>
                        {t('apTitle')}
                      </div>
                      <div style={{ fontSize: 9.5, color: 'var(--txt-dim)' }}>
                        {t('apDesc')}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => {
                        const next = !autopilotOn;
                        setAutopilotOn(next);
                        saveActiveFutConfig({ autopilot_enabled: next }).catch(() => {});
                      }}
                      style={{
                        padding: '5px 10px',
                        borderRadius: 5,
                        border: `1.5px solid ${autopilotOn ? '#c084fc' : 'var(--border-hi)'}`,
                        background: autopilotOn ? '#9333ea' : '#111827',
                        color: '#fff',
                        fontWeight: 900,
                        fontSize: 10.5,
                        cursor: 'pointer',
                        whiteSpace: 'nowrap',
                        fontFamily: 'inherit',
                      }}
                    >
                      {autopilotOn ? t('apOn') : t('apEnable')}
                    </button>
                  </div>
                  {autopilotOn && (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 7, paddingTop: 6, borderTop: '1px solid rgba(168,85,247,0.32)' }}>
                      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr auto', gap: 6, alignItems: 'end' }}>
                        <label style={{ fontSize: 10, color: 'var(--amber-bright)', fontWeight: 800 }}>
                          {t('apKpiInput')}
                          <input
                            type="number"
                            min={2}
                            step="any"
                            value={targetEqStr}
                            onChange={(e) => setTargetEqStr(e.target.value)}
                            style={{ ...inpStyle, borderColor: 'rgba(245,158,11,0.5)' }}
                          />
                        </label>
                        <label style={{ fontSize: 10, color: '#fca5a5', fontWeight: 800 }}>
                          {t('apMaxLossInput')}
                          <input
                            type="number"
                            min={5}
                            max={95}
                            step={5}
                            value={maxLossPct}
                            onChange={(e) => setMaxLossPct(Math.max(5, Math.min(95, Number(e.target.value) || 25)))}
                            style={{ ...inpStyle, borderColor: 'rgba(239,68,68,0.5)' }}
                          />
                        </label>
                        <button
                          type="button"
                          onClick={async () => {
                            await saveActiveFutConfig({
                              autopilot_enabled: true,
                              target_equity_usd: targetEq,
                              max_loss_pct: maxLossPct,
                            });
                            setMsg(`✓ KPI: $${targetEq.toFixed(0)} · Max Loss -${maxLossPct}%`);
                          }}
                          style={{
                            padding: '6px 10px',
                            borderRadius: 4,
                            border: '1px solid #c084fc',
                            background: '#7e22ce',
                            color: '#fff',
                            fontWeight: 900,
                            fontSize: 10.5,
                            cursor: 'pointer',
                            whiteSpace: 'nowrap',
                            fontFamily: 'inherit',
                          }}
                        >
                          {t('apSaveKpi')}
                        </button>
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexWrap: 'wrap' }}>
                        <span style={{ fontSize: 9.5, color: '#d8b4fe', fontWeight: 700 }}>{t('apQuickKpi')}</span>
                        {[45, 60, 100, 200, 500].map((v) => (
                          <button
                            key={`ap-kpi-${v}`}
                            type="button"
                            onClick={() => {
                              setTargetEqStr(String(v));
                              saveActiveFutConfig({ autopilot_enabled: true, target_equity_usd: v, max_loss_pct: maxLossPct })
                                .then(() => setMsg(`✓ Autopilot KPI = $${v}`))
                                .catch(() => {});
                            }}
                            style={{
                              padding: '2px 7px',
                              borderRadius: 4,
                              border: `1px solid ${targetEq === v ? '#f59e0b' : 'rgba(168,85,247,0.45)'}`,
                              background: targetEq === v ? 'rgba(245,158,11,0.25)' : 'transparent',
                              color: targetEq === v ? 'var(--amber-bright)' : '#e9d5ff',
                              fontSize: 10,
                              fontWeight: 800,
                              cursor: 'pointer',
                              fontFamily: 'inherit',
                            }}
                          >
                            ${v}
                          </button>
                        ))}
                      </div>
                      {apStat?.tier_label && (
                        <div style={{ fontSize: 10, fontWeight: 800, color: '#fde68a', padding: '3px 7px', background: 'rgba(0,0,0,0.35)', border: '1px solid rgba(168,85,247,0.45)', borderRadius: 4 }}>
                          {apStat.tier_label} · DD {(apStat.drawdown_pct ?? 0).toFixed(1)}% · Peak ${(apStat.peak_equity_usd ?? eq).toFixed(2)}
                        </div>
                      )}
                      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, fontSize: 10, color: '#e9d5ff' }}>
                        <span>
                          {t('apDynMargin')} <strong>${dynMargin.toFixed(2)}</strong> ({leverage}x = <strong>${(dynMargin * leverage).toFixed(0)}</strong>)
                        </span>
                        <span>· <strong>Max {apStat?.max_open_trades ?? 5} ({apStat?.max_same_dir ?? 3}/dir)</strong></span>
                        <span>· {t('apEarlyExit')} <strong style={{ color: 'var(--green)' }}>{t('onWord')}</strong></span>
                        {(pLong > 0 || pShort > 0) && (
                          <span style={{ color: 'var(--amber-bright)', fontWeight: 800 }}>
                            · {t('apCircuitBreaker')} {pLong > 0 ? `LONG (${pLong}m) ` : ''}{pShort > 0 ? `SHORT (${pShort}m)` : ''}
                          </span>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              );
            })()}
            {/* Quick Virtual Capital Presets — ONLY shown in PAPER mode */}
            {futMode === 'paper' && (
              <div style={{ display: 'flex', alignItems: 'center', gap: 4, marginBottom: 8, flexWrap: 'wrap' }}>
                <span style={{ fontSize: 9.5, color: 'var(--txt-dim)', fontWeight: 700 }}>{t('quickPaperCap')}</span>
                {[12, 50, 100, 500, 1000].map((v) => (
                  <button
                    key={`cap-${v}`}
                    onClick={() => {
                      setInitBalStr(String(v));
                      setTargetEqStr(String(v * 5));
                    }}
                    style={{
                      padding: '2px 7px',
                      background: initBal === v ? '#38bdf8' : 'transparent',
                      color: initBal === v ? '#000' : 'var(--txt)',
                      border: `1px solid ${initBal === v ? '#38bdf8' : 'var(--border-hi)'}`,
                      fontSize: 10,
                      fontWeight: 800,
                      cursor: 'pointer',
                      fontFamily: 'inherit',
                    }}
                  >
                    ${v}
                  </button>
                ))}
              </div>
            )}
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
              {futMode === 'live' ? (
                <div style={{ fontSize: 10, color: 'var(--green)', fontWeight: 700 }}>
                  {t('liveWalletReadonly')}
                  <div style={{ ...inpStyle, color: 'var(--green)', background: '#07110b', borderColor: 'rgba(0,230,118,0.4)' }}>
                    ${(fl?.wallet_balance ?? 0).toFixed(2)} USDT
                  </div>
                </div>
              ) : (
                <label style={{ fontSize: 10, color: '#38bdf8', fontWeight: 700 }}>
                  {t('paperInitInput')}
                  <input
                    type="number"
                    min={1}
                    step="any"
                    value={initBalStr}
                    onChange={(e) => setInitBalStr(e.target.value)}
                    style={inpStyle}
                  />
                </label>
              )}
              <label style={{ fontSize: 10, color: 'var(--amber-bright)', fontWeight: 700 }}>
                {t('kpiTargetInput')}
                <input
                  type="number"
                  min={2}
                  step="any"
                  value={targetEqStr}
                  onChange={(e) => setTargetEqStr(e.target.value)}
                  style={inpStyle}
                />
              </label>
              <label style={{ fontSize: 10, color: 'var(--red)', fontWeight: 700 }}>
                {t('maxLossInput')}
                <input type="number" min={5} max={95} step={5} value={maxLossPct} onChange={(e) => setMaxLossPct(Math.max(5, Math.min(95, Number(e.target.value) || 50)))} style={inpStyle} />
              </label>
              <label style={{ fontSize: 10, color: 'var(--txt-dim)' }}>
                {t('marginInput')}
                <input type="number" min={1} step={0.5} value={margin} onChange={(e) => setMargin(Math.max(1, Number(e.target.value) || 3))} style={inpStyle} />
              </label>
              <label style={{ fontSize: 10, color: 'var(--txt-dim)' }}>
                {t('leverageInput')}
                <input type="number" min={1} max={20} step={1} value={leverage} onChange={(e) => setLeverage(Math.max(1, Math.min(20, Number(e.target.value) || 5)))} style={inpStyle} />
              </label>
              <label style={{ fontSize: 10, color: 'var(--txt-dim)' }}>
                {t('slInput')}
                <input type="number" min={0.1} step={0.05} value={slPct} onChange={(e) => setSlPct(Math.max(0.1, Number(e.target.value) || 0.35))} style={inpStyle} />
              </label>
              <label style={{ fontSize: 10, color: 'var(--txt-dim)' }}>
                {t('tpInput')}
                <input type="number" min={0.2} step={0.1} value={tpPct} onChange={(e) => setTpPct(Math.max(0.2, Number(e.target.value) || 0.9))} style={inpStyle} />
              </label>
              <label style={{ fontSize: 10, color: 'var(--green)' }}>
                {t('trailInput')}
                <input type="number" min={0.1} step={0.05} value={trailAct} onChange={(e) => setTrailAct(Math.max(0.1, Number(e.target.value) || 0.3))} style={inpStyle} />
              </label>
            </div>

            {/* Real Binance Futures Min-Notional Guide */}
            <div
              style={{
                marginTop: 8,
                padding: '6px 8px',
                background: '#05070a',
                border: '1px dashed var(--border-hi)',
                fontSize: 10,
                display: 'flex',
                flexDirection: 'column',
                gap: 3,
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', color: 'var(--txt-hi)', fontWeight: 700 }}>
                <span>{t('notionalLabel')} (${margin} × {leverage}x):</span>
                <span style={{ color: '#38bdf8' }}>${curNotional.toFixed(1)}</span>
              </div>
              <div style={{ color: 'var(--txt-dim)' }}>
                {t('minNotionalNote')}
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', gap: 4 }}>
                <span style={{ color: curNotional >= 5 ? 'var(--green)' : 'var(--amber-bright)' }}>
                  BNB ≥ $5 ({curNotional >= 5 ? t('enoughWord') : `${t('needWord')} ≥$${(5 / leverage).toFixed(1)}`})
                </span>
                <span style={{ color: curNotional >= 20 ? 'var(--green)' : 'var(--amber-bright)' }}>
                  ETH ≥ $20 ({curNotional >= 20 ? t('enoughWord') : `${t('needWord')} ≥$${(20 / leverage).toFixed(1)}`})
                </span>
                <span style={{ color: curNotional >= 50 ? 'var(--green)' : 'var(--amber-bright)' }}>
                  BTC ≥ $50 ({curNotional >= 50 ? t('enoughWord') : `${t('needWord')} ≥$${(50 / leverage).toFixed(1)}`})
                </span>
              </div>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: futMode === 'live' ? '1fr' : '1fr 1fr', gap: 6, marginTop: 10 }}>
              <button
                onClick={handleSave}
                disabled={busy}
                style={{ padding: '7px', background: 'rgba(255,176,0,0.12)', color: 'var(--amber-bright)', border: '1px solid var(--amber)', fontWeight: 800, fontSize: 10.5, cursor: 'pointer', fontFamily: 'inherit' }}
              >
                {futMode === 'live' ? t('btnSaveLive') : t('btnSavePaper')}
              </button>
              {futMode === 'paper' && (
                <button
                  onClick={handleReset}
                  disabled={busy}
                  style={{ padding: '7px', background: 'rgba(56,189,248,0.14)', color: '#38bdf8', border: '1px solid #38bdf8', fontWeight: 800, fontSize: 10.5, cursor: 'pointer', fontFamily: 'inherit' }}
                >
                  {t('btnResetPaper')} (${initBal} → ${targetEq})
                </button>
              )}
            </div>
          </Panel>
        </div>

        {/* COLUMN 2 (CENTER): 3-ASSET RADAR CARDS + LIVE CHART + OPEN POSITIONS */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <Panel title={t('panelRadar')}>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(145px, 1fr))', gap: 7 }}>
              {futSymbols.map((sym) => {
                const snap = fs?.assets.find((x) => x.symbol === sym);
                const stateMap: Record<FutSym, boolean> = {
                  BTCUSDT: btcOn,
                  ETHUSDT: ethOn,
                  BNBUSDT: bnbOn,
                  SOLUSDT: solOn,
                  XRPUSDT: xrpOn,
                  DOGEUSDT: dogeOn,
                  ADAUSDT: adaOn,
                  NEARUSDT: nearOn,
                  SUIUSDT: suiOn,
                  LINKUSDT: linkOn,
                  AVAXUSDT: avaxOn,
                  UNIUSDT: uniOn,
                  LTCUSDT: extraOn.LTCUSDT ?? true,
                  DOTUSDT: extraOn.DOTUSDT ?? true,
                  ATOMUSDT: extraOn.ATOMUSDT ?? true,
                  ETCUSDT: extraOn.ETCUSDT ?? true,
                  FILUSDT: extraOn.FILUSDT ?? true,
                  ALGOUSDT: extraOn.ALGOUSDT ?? true,
                  AAVEUSDT: extraOn.AAVEUSDT ?? true,
                  BCHUSDT: extraOn.BCHUSDT ?? true,
                  TRXUSDT: extraOn.TRXUSDT ?? true,
                };
                const checked = stateMap[sym];
                const selectedChart = chartSym === sym;
                const sig = snap?.signal_side;
                const toggleAsset = (v: boolean) => {
                  const next = { ...stateMap, [sym]: v };
                  setBtcOn(next.BTCUSDT);
                  setEthOn(next.ETHUSDT);
                  setBnbOn(next.BNBUSDT);
                  setSolOn(next.SOLUSDT);
                  setXrpOn(next.XRPUSDT);
                  setDogeOn(next.DOGEUSDT);
                  setAdaOn(next.ADAUSDT);
                  setNearOn(next.NEARUSDT);
                  setSuiOn(next.SUIUSDT);
                  setLinkOn(next.LINKUSDT);
                  setAvaxOn(next.AVAXUSDT);
                  setUniOn(next.UNIUSDT);
                  setExtraOn({
                    LTCUSDT: next.LTCUSDT,
                    DOTUSDT: next.DOTUSDT,
                    ATOMUSDT: next.ATOMUSDT,
                    ETCUSDT: next.ETCUSDT,
                    FILUSDT: next.FILUSDT,
                    ALGOUSDT: next.ALGOUSDT,
                    AAVEUSDT: next.AAVEUSDT,
                    BCHUSDT: next.BCHUSDT,
                    TRXUSDT: next.TRXUSDT,
                  });
                  saveActiveFutConfig({
                    btc_enabled: next.BTCUSDT,
                    eth_enabled: next.ETHUSDT,
                    bnb_enabled: next.BNBUSDT,
                    sol_enabled: next.SOLUSDT,
                    xrp_enabled: next.XRPUSDT,
                    doge_enabled: next.DOGEUSDT,
                    ada_enabled: next.ADAUSDT,
                    near_enabled: next.NEARUSDT,
                    sui_enabled: next.SUIUSDT,
                    link_enabled: next.LINKUSDT,
                    avax_enabled: next.AVAXUSDT,
                    uni_enabled: next.UNIUSDT,
                    ltc_enabled: next.LTCUSDT,
                    dot_enabled: next.DOTUSDT,
                    atom_enabled: next.ATOMUSDT,
                    etc_enabled: next.ETCUSDT,
                    fil_enabled: next.FILUSDT,
                    algo_enabled: next.ALGOUSDT,
                    aave_enabled: next.AAVEUSDT,
                    bch_enabled: next.BCHUSDT,
                    trx_enabled: next.TRXUSDT,
                  }).catch(() => {});
                };
                return (
                  <div
                    key={sym}
                    onClick={() => setChartSym(sym)}
                    style={{
                      padding: '7px 9px',
                      background: selectedChart ? 'rgba(56,189,248,0.14)' : '#06080c',
                      border: `1px solid ${selectedChart ? '#38bdf8' : checked ? 'var(--border-hi)' : 'var(--border)'}`,
                      cursor: 'pointer',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 3,
                      opacity: checked ? 1 : 0.55,
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <label
                        onClick={(e) => e.stopPropagation()}
                        style={{ display: 'inline-flex', alignItems: 'center', gap: 5, cursor: 'pointer', fontWeight: 800, fontSize: 11.5, color: selectedChart ? '#38bdf8' : 'var(--txt-hi)' }}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={(e) => toggleAsset(e.target.checked)}
                          style={{ accentColor: '#38bdf8', cursor: 'pointer', margin: 0, width: 13, height: 13 }}
                        />
                        {sym.replace('USDT', '')}
                      </label>
                      <span
                        style={{
                          fontSize: 9,
                          fontWeight: 800,
                          padding: '1px 5px',
                          color: sig === 'LONG' ? 'var(--green)' : sig === 'SHORT' ? 'var(--red)' : 'var(--txt-dim)',
                          border: `1px solid ${sig === 'LONG' ? 'var(--green)' : sig === 'SHORT' ? 'var(--red)' : 'var(--border-hi)'}`,
                        }}
                      >
                        {sig ? (sig === 'LONG' ? '▲ LONG' : '▼ SHORT') : t('waitBadge')}
                      </span>
                    </div>
                    <div style={{ fontSize: 14.5, fontWeight: 800, fontFamily: 'monospace', color: 'var(--txt-hi)' }}>
                      {fmtFutPx(sym, snap?.price)}
                    </div>
                    <div style={{ fontSize: 9.5, color: 'var(--txt-dim)' }}>
                      {snap?.regime ? `ADX ${snap.adx14} · CVD ${snap.taker_buy_pct}%` : t('scanning')}
                    </div>
                    <div
                      style={{
                        fontSize: 9,
                        fontWeight: 700,
                        color: curNotional >= futuresMinNotional[sym] ? 'var(--green)' : 'var(--amber-bright)',
                        borderTop: '1px dashed var(--border)',
                        paddingTop: 2,
                        marginTop: 1,
                      }}
                    >
                      Min ${futuresMinNotional[sym]}{' '}
                      {curNotional >= futuresMinNotional[sym]
                        ? `· ${t('okReal')}`
                        : `· ${t('needWord')} ≥$${(futuresMinNotional[sym] / leverage).toFixed(1)}`}
                    </div>
                  </div>
                );
              })}
            </div>
          </Panel>

          {/* LIVE TRADINGVIEW FUTURES CHART */}
          <div style={{ border: '1px solid var(--border)', background: 'var(--bg-panel)', display: 'flex', flexDirection: 'column' }}>
            <div style={{ ...panelTitleStyle, display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 4 }}>
              <span>{t('chartTitle')} · {chartSym} ({t('tfWord')} {futTf.toUpperCase()})</span>
              <div style={{ display: 'flex', gap: 3, flexWrap: 'wrap' }}>
                {futSymbols.map((s) => (
                  <button
                    key={s}
                    onClick={() => setChartSym(s)}
                    style={{
                      padding: '1px 6px',
                      background: chartSym === s ? '#38bdf8' : 'transparent',
                      color: chartSym === s ? '#000' : 'var(--txt-dim)',
                      border: `1px solid ${chartSym === s ? '#38bdf8' : 'var(--border-hi)'}`,
                      fontSize: 9.5,
                      fontWeight: 800,
                      cursor: 'pointer',
                      fontFamily: 'inherit',
                    }}
                  >
                    {s.replace('USDT', '')}
                  </button>
                ))}
                {(['1h', '2h', '3h', '4h'] as const).map((t) => (
                  <button
                    key={t}
                    onClick={() => {
                      setFutTf(t);
                      saveActiveFutConfig({ timeframe: t }).catch(() => {});
                    }}
                    style={{
                      padding: '1px 7px',
                      background: futTf === t ? 'var(--amber)' : 'transparent',
                      color: futTf === t ? '#000' : 'var(--txt-dim)',
                      border: `1px solid ${futTf === t ? 'var(--amber)' : 'var(--border-hi)'}`,
                      fontSize: 10,
                      fontWeight: 800,
                      cursor: 'pointer',
                      fontFamily: 'inherit',
                    }}
                  >
                    {t.toUpperCase()}
                  </button>
                ))}
              </div>
            </div>
            <iframe
              key={`${chartSym}-${futTf}`}
              title={`TradingView ${chartSym} ${futTf}`}
              src={`https://s.tradingview.com/widgetembed/?symbol=BINANCE%3A${chartSym}.P&interval=${futTf === '1h' ? '60' : futTf === '2h' ? '120' : futTf === '3h' ? '180' : '240'}&theme=dark&style=1&timezone=Asia%2FHo_Chi_Minh&hide_top_toolbar=0&hide_legend=0&save_image=0&allow_symbol_change=0`}
              style={{ width: '100%', height: 290, border: 'none', display: 'block' }}
            />
          </div>

          {/* OPEN POSITIONS (LIVE OR PAPER) */}
          {futMode === 'live' ? (
            <Panel title={`${t('panelOpenLive')} (${fl?.open_positions.length ?? 0})`}>
              {!fl || !fl.open_positions.length ? (
                <div style={{ padding: '10px 4px', fontSize: 11.5, color: 'var(--txt-dim)' }}>
                  {fl?.auto_enabled ? t('openLiveWaiting') : t('openLiveEmpty')}
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {fl.open_positions.map((pos) => {
                    const col = pos.unrealized_pnl >= 0 ? 'var(--green)' : 'var(--red)';
                    return (
                      <div
                        key={pos.symbol}
                        style={{
                          padding: '8px 10px',
                          background: '#06080c',
                          borderLeft: `3px solid ${pos.side === 'LONG' ? 'var(--green)' : 'var(--red)'}`,
                          borderTop: '1px solid var(--border)',
                          borderRight: '1px solid var(--border)',
                          borderBottom: '1px solid var(--border)',
                          display: 'flex',
                          justifyContent: 'space-between',
                          alignItems: 'center',
                          gap: 8,
                        }}
                      >
                        <div>
                          <div style={{ fontSize: 12, fontWeight: 800 }}>
                            <span style={{ color: pos.side === 'LONG' ? 'var(--green)' : 'var(--red)' }}>
                              {pos.side === 'LONG' ? '▲ LONG' : '▼ SHORT'} {pos.symbol}
                            </span>{' '}
                            · {t('marginWord')} ${pos.margin_usd} × {pos.leverage}x ({t('notionalWord')} ${pos.notional_usd.toFixed(0)})
                          </div>
                          <div style={{ fontSize: 10.5, color: 'var(--txt)', marginTop: 2 }}>
                            {t('entryWord')}: <strong>{fmtFutPx(pos.symbol, pos.entry_price)}</strong> · {t('serverSlTpRunning')}
                          </div>
                        </div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                          <div style={{ textAlign: 'right' }}>
                            <div style={{ fontSize: 15, fontWeight: 800, color: col }}>
                              {pos.unrealized_pnl >= 0 ? '+' : ''}${pos.unrealized_pnl.toFixed(2)}
                            </div>
                            <div style={{ fontSize: 10, color: col }}>
                              {pos.unrealized_pnl_pct >= 0 ? '+' : ''}{pos.unrealized_pnl_pct.toFixed(1)}%
                            </div>
                          </div>
                          <button
                            onClick={() => {
                              if (window.confirm(`${t('confirmCloseReal')} (${pos.side} ${pos.symbol})`)) {
                                closeFuturesLivePosition(pos.symbol);
                              }
                            }}
                            style={{ padding: '4px 9px', background: '#2a0b0b', color: 'var(--red)', border: '1px solid var(--red)', fontSize: 10, fontWeight: 800, cursor: 'pointer', fontFamily: 'inherit' }}
                          >
                            {t('btnCloseReal')}
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </Panel>
          ) : (
          <Panel title={`${t('panelOpenPaper')} (${fs?.open_trades.length ?? 0})`}>
            {!fs || !fs.open_trades.length ? (
              <div style={{ padding: '10px 4px', fontSize: 11.5, color: 'var(--txt-dim)' }}>
                {fs?.running ? t('openPaperWaiting') : t('openPaperStopped')}
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                {fs.open_trades.map((trItem) => {
                  const pnl = trItem.unrealized_pnl ?? 0;
                  const col = pnl >= 0 ? 'var(--green)' : 'var(--red)';
                  const dec = trItem.symbol === 'BTCUSDT' ? 1 : 2;
                  return (
                    <div
                      key={trItem.id}
                      style={{
                        padding: '8px 10px',
                        background: '#06080c',
                        borderLeft: `3px solid ${trItem.side === 'LONG' ? 'var(--green)' : 'var(--red)'}`,
                        borderTop: '1px solid var(--border)',
                        borderRight: '1px solid var(--border)',
                        borderBottom: '1px solid var(--border)',
                        display: 'flex',
                        justifyContent: 'space-between',
                        alignItems: 'center',
                        gap: 8,
                        flexWrap: 'wrap',
                      }}
                    >
                      <div>
                        <div style={{ fontSize: 12, fontWeight: 800 }}>
                          <span style={{ color: trItem.side === 'LONG' ? 'var(--green)' : 'var(--red)' }}>
                            {trItem.side === 'LONG' ? '▲ LONG' : '▼ SHORT'} {trItem.symbol}
                          </span>{' '}
                          · {t('marginWord')} ${trItem.margin_usd} × {trItem.leverage}x ({t('notionalWord')} ${trItem.notional_usd.toFixed(0)})
                        </div>
                        <div style={{ fontSize: 10.5, color: 'var(--txt)', marginTop: 2 }}>
                          {t('entryWord')}: <strong>${trItem.entry_price.toFixed(dec)}</strong> → {t('nowWord')}: <strong>${(trItem.mark_price ?? trItem.entry_price).toFixed(dec)}</strong> · SL: <span style={{ color: trItem.trailing_active ? 'var(--green)' : 'var(--red)' }}>${trItem.sl_price.toFixed(dec)}{trItem.trailing_active ? ' (🔒 Trailing)' : ''}</span> · TP: <span style={{ color: 'var(--green)' }}>${trItem.tp_price.toFixed(dec)}</span>
                        </div>
                        <div style={{ fontSize: 10, color: 'var(--txt-dim)', marginTop: 1 }}>{trItem.reason}</div>
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                        <div style={{ textAlign: 'right' }}>
                          <div style={{ fontSize: 15, fontWeight: 800, color: col }}>
                            {pnl >= 0 ? '+' : ''}${pnl.toFixed(3)}
                          </div>
                          <div style={{ fontSize: 10, color: col }}>
                            {(trItem.unrealized_pnl_pct ?? 0) >= 0 ? '+' : ''}{(trItem.unrealized_pnl_pct ?? 0).toFixed(1)}%
                          </div>
                        </div>
                        <button
                          onClick={() => closeFuturesSimTrade(trItem.id)}
                          style={{ padding: '4px 9px', background: '#2a0b0b', color: 'var(--red)', border: '1px solid var(--red)', fontSize: 10, fontWeight: 800, cursor: 'pointer', fontFamily: 'inherit' }}
                        >
                          {t('btnClosePaper')}
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </Panel>
          )}
        </div>

        {/* COLUMN 3 (RIGHT): ALL ENABLED COINS COUNCIL BOARD + SELECTED COIN BOT COUNCIL + STATS + CLOSED HISTORY */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {(() => {
            const enabledMap: Record<string, boolean> = {
              BTCUSDT: btcOn,
              ETHUSDT: ethOn,
              BNBUSDT: bnbOn,
              SOLUSDT: solOn,
              XRPUSDT: xrpOn,
              DOGEUSDT: dogeOn,
              ADAUSDT: adaOn,
              NEARUSDT: nearOn,
              SUIUSDT: suiOn,
              LINKUSDT: linkOn,
              AVAXUSDT: avaxOn,
              UNIUSDT: uniOn,
              LTCUSDT: extraOn.LTCUSDT ?? true,
              DOTUSDT: extraOn.DOTUSDT ?? true,
              ATOMUSDT: extraOn.ATOMUSDT ?? true,
              ETCUSDT: extraOn.ETCUSDT ?? true,
              FILUSDT: extraOn.FILUSDT ?? true,
              ALGOUSDT: extraOn.ALGOUSDT ?? true,
              AAVEUSDT: extraOn.AAVEUSDT ?? true,
              BCHUSDT: extraOn.BCHUSDT ?? true,
              TRXUSDT: extraOn.TRXUSDT ?? true,
            };
            const enabledAssets = (fs?.assets ?? []).filter((a) => enabledMap[a.symbol]);
            return (
              <Panel title={`${t('panelCouncilBoard')} · ${enabledAssets.length} ${t('enabledCoinsWord')} (${futTf.toUpperCase()})`}>
                {!enabledAssets.length ? (
                  <div style={{ fontSize: 11, color: 'var(--txt-dim)', padding: '6px 2px' }}>
                    {t('noCoinsSelected')}
                  </div>
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                    {enabledAssets.map((a) => {
                      const c = a.council;
                      const isSel = chartSym === a.symbol;
                      const approved = a.signal_side === 'LONG' || a.signal_side === 'SHORT';
                      const badgeBg =
                        a.signal_side === 'LONG'
                          ? 'rgba(34,197,94,0.22)'
                          : a.signal_side === 'SHORT'
                            ? 'rgba(239,68,68,0.22)'
                            : 'rgba(245,158,11,0.12)';
                      const badgeColor =
                        a.signal_side === 'LONG'
                          ? 'var(--green)'
                          : a.signal_side === 'SHORT'
                            ? 'var(--red)'
                            : 'var(--amber-bright)';
                      const badgeText =
                        a.signal_side === 'LONG'
                          ? t('approveLong')
                          : a.signal_side === 'SHORT'
                            ? t('approveShort')
                            : t('waitSetup');
                      return (
                        <button
                          key={a.symbol}
                          type="button"
                          onClick={() => setChartSym(a.symbol as any)}
                          style={{
                            textAlign: 'left',
                            padding: '7px 9px',
                            borderRadius: 6,
                            cursor: 'pointer',
                            border: isSel
                              ? '1.5px solid #38bdf8'
                              : approved
                                ? `1px solid ${badgeColor}`
                                : '1px solid var(--border)',
                            background: isSel ? 'rgba(56,189,248,0.12)' : 'rgba(255,255,255,0.025)',
                            display: 'flex',
                            flexDirection: 'column',
                            gap: 4,
                          }}
                        >
                          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                              <strong style={{ fontSize: 12, color: isSel ? '#38bdf8' : 'var(--txt-hi)' }}>
                                {a.symbol.replace('USDT', '')}
                              </strong>
                              <span style={{ fontSize: 10.5, fontFamily: 'var(--mono)', color: 'var(--txt-dim)' }}>
                                {fmtFutPx(a.symbol, a.price)}
                              </span>
                              <span
                                style={{
                                  fontSize: 10,
                                  fontFamily: 'var(--mono)',
                                  color: (a.delta_pct ?? 0) >= 0 ? 'var(--green)' : 'var(--red)',
                                }}
                              >
                                {(a.delta_pct ?? 0) >= 0 ? '+' : ''}
                                {(a.delta_pct ?? 0).toFixed(2)}%
                              </span>
                            </div>
                            <span
                              style={{
                                fontSize: 10,
                                fontWeight: 800,
                                padding: '2px 7px',
                                borderRadius: 4,
                                background: badgeBg,
                                color: badgeColor,
                              }}
                            >
                              {badgeText}
                            </span>
                          </div>
                          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 10, color: 'var(--txt-dim)' }}>
                            <span>
                              ADX <strong style={{ color: (c?.adx14 ?? 0) >= 22 ? 'var(--green)' : 'var(--amber-bright)' }}>{(c?.adx14 ?? 0).toFixed(0)}</strong>
                              {' · '}
                              {futTf === '4h' ? '1D' : '4H'} <strong style={{ color: a.htf_dir === 'UP' || a.htf_dir === 'LONG' ? 'var(--green)' : a.htf_dir === 'DOWN' || a.htf_dir === 'SHORT' ? 'var(--red)' : 'var(--txt-dim)' }}>{a.htf_dir === 'UP' || a.htf_dir === 'LONG' ? 'LONG' : a.htf_dir === 'DOWN' || a.htf_dir === 'SHORT' ? 'SHORT' : t('flatWord')}</strong>
                            </span>
                            <span style={{ display: 'flex', gap: 6, fontFamily: 'var(--mono)', fontWeight: 700 }}>
                              <span style={{ color: 'var(--green)' }}>▲{c?.up_votes ?? 0}</span>
                              <span style={{ color: 'var(--red)' }}>▼{c?.down_votes ?? 0}</span>
                              <span style={{ color: 'var(--amber)' }}>●{c?.neutral_votes ?? 0}</span>
                            </span>
                          </div>
                        </button>
                      );
                    })}
                  </div>
                )}
              </Panel>
            );
          })()}

          <Panel title={`${t('panelBotDetail')} · ${chartSym.replace('USDT', '/USDT')} (${t('clickAboveHint')})`}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6, fontSize: 10.5 }}>
              <span style={{ color: '#38bdf8', fontWeight: 800 }}>
                {chartSym.replace('USDT', '/USDT')} · {fmtFutPx(chartSym, selectedAsset?.price)}
              </span>
              <span style={{ color: selectedAsset?.signal_side === 'LONG' ? 'var(--green)' : selectedAsset?.signal_side === 'SHORT' ? 'var(--red)' : 'var(--amber-bright)', fontWeight: 700 }}>
                {selectedAsset?.signal_side
                  ? (selectedAsset.signal_side === 'LONG' ? t('triggerLong') : t('triggerShort'))
                  : (selectedAsset?.signal_reason || t('waitingConsensus'))}
              </span>
            </div>
            <CouncilPanel council={selectedAsset?.council ?? null} />
          </Panel>

          {futMode === 'live' ? (
            <>
              <Panel title={t('panelLiveStats')}>
                <Row k={t('statWallet')} v={`$${(fl?.wallet_balance ?? 0).toFixed(2)}`} mono hi />
                <Row k={t('statAvail')} v={`$${(fl?.available_balance ?? 0).toFixed(2)}`} mono />
                <Row k={t('statUnreal')} v={`${(fl?.unrealized_pnl ?? 0) >= 0 ? '+' : ''}${(fl?.unrealized_pnl ?? 0).toFixed(2)}`} colored={fl?.unrealized_pnl ?? 0} mono hi />
                <Row k={t('statApiPerm')} v={fl?.enable_futures_api ? t('statPermOk') : t('statPermNo')} colored={fl?.enable_futures_api ? 1 : -1} />
                <Row k={t('statAlgoOrders')} v={`${fl?.open_algo_orders.length ?? 0} ${t('ordersProtecting')}`} mono />
              </Panel>

              <Panel title={`${t('panelLiveHistory')} (${fl?.orders.length ?? 0})`}>
                {!fl || !fl.orders.length ? (
                  <div style={{ padding: '14px 4px', fontSize: 11, color: 'var(--txt-dim)' }}>
                    {t('liveHistoryEmpty')}
                  </div>
                ) : (
                  <div style={{ maxHeight: 420, overflowY: 'auto' }}>
                    <table style={tableStyle}>
                      <thead>
                        <tr>
                          <Th>{t('colTime')}</Th>
                          <Th>{t('colPair')}</Th>
                          <Th>{t('colOrder')}</Th>
                          <Th right>{t('colPrice')}</Th>
                          <Th right>{t('colStatus')}</Th>
                        </tr>
                      </thead>
                      <tbody>
                        {fl.orders.map((o) => (
                          <tr key={o.id} title={o.error || o.reason}>
                            <Td dim>{fmtTime(o.ts)}</Td>
                            <Td bold>{o.symbol.replace('USDT', '')}</Td>
                            <Td color={o.side.includes('LONG') ? 'var(--green)' : 'var(--red)'} bold>
                              {o.side} ({o.qty})
                            </Td>
                            <Td right dim>{fmtFutPx(o.symbol, o.entry_price)}</Td>
                            <Td right bold color={o.status === 'FILLED' || o.status === 'CLOSED' ? 'var(--green)' : 'var(--red)'}>
                              {o.status}
                            </Td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </Panel>
            </>
          ) : (
            <>
              <Panel title={t('panelPaperStats')}>
                <Row k={t('statInitCap')} v={`$${initBal.toFixed(2)}`} mono />
                <Row k={t('statRealized')} v={`${(fs?.realized_pnl ?? 0) >= 0 ? '+' : ''}$${(fs?.realized_pnl ?? 0).toFixed(3)}`} colored={fs?.realized_pnl ?? 0} mono hi />
                <Row k={t('statUnreal')} v={`${(fs?.unrealized_pnl ?? 0) >= 0 ? '+' : ''}$${(fs?.unrealized_pnl ?? 0).toFixed(3)}`} colored={fs?.unrealized_pnl ?? 0} mono />
                <Row k={t('statLocked')} v={`$${(fs?.locked_margin ?? 0).toFixed(2)}`} mono />
                <Row k={t('statFee')} v={t('statFeeVal')} dim />
                <Row k={t('statMode')} v={t('statModeVal')} colored={1} />
              </Panel>

              <Panel title={`${t('panelPaperHistory')} (${fs?.history.length ?? 0})`}>
            {!fs || !fs.history.length ? (
              <div style={{ padding: '14px 4px', fontSize: 11, color: 'var(--txt-dim)' }}>
                {t('paperHistoryEmpty')}
              </div>
            ) : (
              <div style={{ maxHeight: 460, overflowY: 'auto' }}>
                <table style={tableStyle}>
                  <thead>
                    <tr>
                      <Th>{t('colTime')}</Th>
                      <Th>{t('colPair')}</Th>
                      <Th>{t('colOrder')}</Th>
                      <Th right>{t('colEntryExit')}</Th>
                      <Th right>{t('colPnl')}</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {fs.history.map((t) => (
                      <tr key={t.id} title={t.close_reason || t.reason}>
                        <Td dim>{fmtTime(t.closed_ts ?? t.opened_ts)}</Td>
                        <Td bold>{t.symbol.replace('USDT', '')}</Td>
                        <Td color={t.side === 'LONG' ? 'var(--green)' : 'var(--red)'} bold>
                          {t.side} {t.leverage}x
                        </Td>
                        <Td right dim>
                          {t.entry_price.toFixed(t.symbol === 'BTCUSDT' ? 1 : 2)} → {(t.exit_price ?? t.entry_price).toFixed(t.symbol === 'BTCUSDT' ? 1 : 2)}
                        </Td>
                        <Td right bold color={t.pnl_usd >= 0 ? 'var(--green)' : 'var(--red)'}>
                          {t.pnl_usd >= 0 ? '+' : ''}${t.pnl_usd.toFixed(2)}
                        </Td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function SimHistoryTable({ sim }: { sim: SimState | null }) {
  const sessions = sim?.sessions ?? [];
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      {sessions.length > 0 && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          {sessions.slice(0, 3).map((s) => (
            <div
              key={s.id}
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                fontSize: 10.5,
                padding: '4px 6px',
                background: 'rgba(255,255,255,0.03)',
                borderLeft: `2px solid ${s.status === 'RUNNING' ? 'var(--green)' : s.status === 'BUSTED' ? 'var(--red)' : 'var(--txt-dim)'}`,
              }}
            >
              <span>
                <strong style={{ color: 'var(--txt-hi)' }}>Phiên #{s.id}</strong>{' '}
                <span style={{ color: 'var(--txt-dim)' }}>({fmtTime(s.started_ts)})</span> ·{' '}
                <span style={{ color: s.status === 'RUNNING' ? 'var(--green)' : 'var(--red)' }}>
                  {s.status === 'RUNNING' ? 'ĐANG CHẠY' : s.status === 'BUSTED' ? 'CHÁY $0' : s.status}
                </span>
              </span>
              <span>
                Vốn ${s.start_balance.toFixed(0)} → Đỉnh ${s.peak_balance.toFixed(0)} →{' '}
                <strong style={{ color: s.pnl >= 0 ? 'var(--green)' : 'var(--red)' }}>
                  {s.pnl >= 0 ? '+' : ''}${s.pnl.toFixed(0)}
                </strong>{' '}
                ({s.wins}W/{s.losses}L)
              </span>
            </div>
          ))}
        </div>
      )}

      {!sim || !sim.history.length ? (
        <Empty>Chưa có lệnh giả lập nào chốt sổ — Bot sẽ tự vào lệnh $100 ở nến 5m tiếp theo!</Empty>
      ) : (
        <div style={{ overflowX: 'auto', width: '100%' }}>
          <table style={tableStyle}>
            <thead>
              <tr>
                <Th>GIỜ</Th>
                <Th>CỬA</Th>
                <Th>LÝ DO</Th>
                <Th right>VÀO → CHỐT</Th>
                <Th right>LỜI / LỖ</Th>
                <Th right>SỐ DƯ</Th>
              </tr>
            </thead>
            <tbody>
              {sim.history.map((t) => {
                const c =
                  t.status === 'WIN'
                    ? 'var(--green)'
                    : t.status === 'LOSS'
                      ? 'var(--red)'
                      : 'var(--amber)';
                return (
                  <tr key={t.id}>
                    <Td dim>{fmtTime(t.settle_ts)}</Td>
                    <Td color={t.side === 'UP' ? 'var(--green)' : 'var(--red)'} bold>
                      {t.source === 'AUTO' ? '🤖 ' : ''}{t.side === 'UP' ? 'TĂNG' : 'GIẢM'} ${t.stake}
                    </Td>
                    <Td dim wrap>{t.reason || 'Thủ công'}</Td>
                    <Td right dim>
                      {t.entry_price.toFixed(0)} → {t.settle_price?.toFixed(0) ?? '—'}
                    </Td>
                    <Td right color={c} bold>
                      {t.pnl > 0 ? `+$${t.pnl.toFixed(1)}` : t.pnl < 0 ? `-$${Math.abs(t.pnl).toFixed(1)}` : 'HÒA'}
                    </Td>
                    <Td right>
                      {t.balance_after != null ? `$${t.balance_after.toFixed(1)}` : '—'}
                    </Td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function LocalMlPanel({ ml }: { ml: LocalMLPrediction | null }) {
  const [busy, setBusy] = useState(false);

  const handleRetrain = async () => {
    setBusy(true);
    try {
      await retrainLocalMl();
    } finally {
      setBusy(false);
    }
  };

  const dirColor =
    ml?.direction === 'UP'
      ? 1
      : ml?.direction === 'DOWN'
        ? -1
        : 0;

  return (
    <div
      style={{
        border: '1px solid var(--border)',
        background: 'var(--bg-panel)',
        display: 'flex',
        flexDirection: 'column',
      }}
    >
      <div
        style={{
          ...panelTitleStyle,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
        }}
      >
        <span>AURA LOCAL ML · TỰ HỌC 3,000 NẾN</span>
        <button
          onClick={handleRetrain}
          disabled={busy || ml?.is_training}
          style={{
            background: 'transparent',
            color: 'var(--amber)',
            border: '1px solid var(--amber)',
            padding: '1px 6px',
            fontSize: 9.5,
            fontWeight: 700,
            cursor: busy ? 'wait' : 'pointer',
            fontFamily: 'inherit',
          }}
        >
          {busy || ml?.is_training ? 'ĐANG TRAIN...' : 'TRAIN LẠI'}
        </button>
      </div>
      <div style={{ padding: '6px 10px' }}>
        <Row k="MÔ HÌNH AURA" v={ml?.model_name || 'Đang khởi tạo...'} hi mono />
        <Row
          k="DỰ ĐOÁN AI 5M"
          v={ml?.label || 'Đang học dữ liệu...'}
          colored={dirColor}
          hi
        />
        <Row
          k="WALK-FORWARD TEST"
          v={ml?.val_accuracy != null ? `${ml.val_accuracy}%` : '—'}
          mono
        />
        <Row
          k="MẪU / CHU KỲ HỌC"
          v={ml?.train_samples ? `${ml.train_samples} nến · #${ml.train_cycles ?? 1}` : '—'}
          dim
          mono
        />
        <Sep />
        <Row k="AUTO-TRADE THẬT" v="ĐÃ KHÓA TẮT · AN TOÀN" colored={1} />
      </div>
    </div>
  );
}

function MarketIntelPanel({ intel }: { intel: MarketIntel | null }) {
  if (!intel) return null;
  const biasColor =
    intel.derivatives_bias === 'UP'
      ? 1
      : intel.derivatives_bias === 'DOWN'
        ? -1
        : 0;
  return (
    <Panel title="AURA INTEL · FUTURES & VĨ MÔ">
      <Row
        k="NẾN 15M (XU HƯỚNG LỚN)"
        v={`${intel.btc_15m_trend}${intel.btc_15m_delta_pct != null ? ` (${intel.btc_15m_delta_pct >= 0 ? '+' : ''}${intel.btc_15m_delta_pct}%)` : ''}`}
        colored={intel.btc_15m_trend === 'UP' ? 1 : intel.btc_15m_trend === 'DOWN' ? -1 : 0}
        mono
      />
      <Row
        k="FUTURES TAKER B/S"
        v={intel.futures_taker_ratio != null ? intel.futures_taker_ratio.toFixed(2) : '—'}
        colored={intel.futures_taker_ratio != null ? (intel.futures_taker_ratio > 1.05 ? 1 : intel.futures_taker_ratio < 0.95 ? -1 : 0) : 0}
        mono
      />
      <Row
        k="OPEN INTEREST 5M"
        v={intel.oi_delta_pct != null ? `${intel.oi_delta_pct >= 0 ? '+' : ''}${intel.oi_delta_pct}%` : '—'}
        colored={intel.oi_delta_pct ?? 0}
        mono
      />
      <Row
        k="FUNDING / L-S RATIO"
        v={`${intel.funding_rate_pct != null ? `${intel.funding_rate_pct >= 0 ? '+' : ''}${intel.funding_rate_pct}%` : '—'} · ${intel.ls_ratio ?? '—'}`}
        dim
        mono
      />
      <Row
        k="ETH 5M / FEAR-GREED"
        v={`${intel.eth_5m_delta_pct != null ? `${intel.eth_5m_delta_pct >= 0 ? '+' : ''}${intel.eth_5m_delta_pct}%` : '—'} · ${intel.fear_greed_val != null ? `${intel.fear_greed_val}` : '—'}`}
        dim
        mono
      />
      <Sep />
      <Row k="TỔNG HỢP FUTURES" v={intel.derivatives_bias} colored={biasColor} hi />
    </Panel>
  );
}

function HourlyStatsPanel({ hourly }: { hourly: HourlyStats | null }) {
  if (!hourly) return null;
  const best = hourly.best_hours || [];
  const worst = hourly.worst_hours || [];
  const all = hourly.all_hours || [];

  return (
    <Panel title={`THỐNG KÊ KHUNG GIỜ · AURA (${hourly.source})`}>
      {all.length === 0 ? (
        <Empty>Chưa đủ dữ liệu khung giờ — Aura sẽ tự gom theo từng giờ trong ngày...</Empty>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          {/* Top High Win-Rate Hours */}
          <div style={{ padding: '5px 7px', background: 'rgba(0, 255, 127, 0.06)', borderLeft: '2px solid var(--green)' }}>
            <div style={{ fontSize: 9.5, color: 'var(--green)', fontWeight: 700, letterSpacing: '0.5px', marginBottom: 3 }}>
              🔥 GIỜ VÀNG (TỶ LỆ ĂN CAO)
            </div>
            {best.length === 0 ? (
              <div style={{ fontSize: 10, color: 'var(--txt-dim)' }}>Đang tích lũy...</div>
            ) : (
              best.map((h) => (
                <div key={`b-${h.hour}`} style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10.5, padding: '1px 0' }}>
                  <span style={{ color: 'var(--txt-hi)', fontWeight: 700 }}>
                    {h.label}–{String((h.hour + 1) % 24).padStart(2, '0')}:00
                  </span>
                  <span style={{ color: 'var(--green)', fontWeight: 700 }}>
                    {h.win_rate_pct}% ({h.wins}W/{h.losses}L)
                  </span>
                </div>
              ))
            )}
          </div>

          {/* Top Low Win-Rate Hours */}
          <div style={{ padding: '5px 7px', background: 'rgba(255, 48, 48, 0.06)', borderLeft: '2px solid var(--red)' }}>
            <div style={{ fontSize: 9.5, color: 'var(--red)', fontWeight: 700, letterSpacing: '0.5px', marginBottom: 3 }}>
              ❄️ GIỜ XẤU (TỶ LỆ ĂN THẤP · TRÁNH)
            </div>
            {worst.length === 0 ? (
              <div style={{ fontSize: 10, color: 'var(--txt-dim)' }}>Chưa có giờ thấp hơn nhóm trên</div>
            ) : (
              worst.map((h) => (
                <div key={`w-${h.hour}`} style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10.5, padding: '1px 0' }}>
                  <span style={{ color: 'var(--txt)', fontWeight: 600 }}>
                    {h.label}–{String((h.hour + 1) % 24).padStart(2, '0')}:00
                  </span>
                  <span style={{ color: 'var(--red)', fontWeight: 700 }}>
                    {h.win_rate_pct}% ({h.wins}W/{h.losses}L)
                  </span>
                </div>
              ))
            )}
          </div>

          {/* Compact All Recorded Hours Table */}
          <div style={{ maxHeight: 165, overflowY: 'auto', borderTop: '1px dashed var(--border)', paddingTop: 4 }}>
            <table style={tableStyle}>
              <thead>
                <tr>
                  <Th>GIỜ</Th>
                  <Th right>W/L</Th>
                  <Th right>TỶ LỆ</Th>
                  <Th right>LỜI/LỖ</Th>
                </tr>
              </thead>
              <tbody>
                {all.map((h) => {
                  const isCur = h.hour === hourly.current_hour;
                  const c = h.win_rate_pct >= 58 ? 'var(--green)' : h.win_rate_pct < 50 ? 'var(--red)' : 'var(--amber)';
                  return (
                    <tr key={h.hour} style={{ background: isCur ? 'rgba(255,176,0,0.08)' : undefined }}>
                      <Td bold={isCur} color={isCur ? 'var(--amber-bright)' : undefined}>
                        {h.label}{isCur ? ' ●' : ''}
                      </Td>
                      <Td right dim>{h.wins}/{h.losses}</Td>
                      <Td right color={c} bold>{h.win_rate_pct}%</Td>
                      <Td right color={h.pnl >= 0 ? 'var(--green)' : 'var(--red)'}>
                        {h.pnl !== 0 ? `${h.pnl > 0 ? '+' : ''}$${h.pnl.toFixed(0)}` : '—'}
                      </Td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </Panel>
  );
}

function LocalLlmPanel({
  info,
  latestResult,
  tf,
}: {
  info: LocalLLMInfo | null;
  latestResult: LocalLLMResult | null;
  tf: '1m' | '5m';
}) {
  const [selectedModel, setSelectedModel] = useState<string>('');
  const [loading, setLoading] = useState<boolean>(false);
  const [localRes, setLocalRes] = useState<LocalLLMResult | null>(null);

  const models = info?.models ?? [];
  const activeModel = selectedModel || info?.default_model || models[0] || '';
  const shown = localRes ?? latestResult;

  const handleAsk = async () => {
    setLoading(true);
    try {
      const r = await askLocalLlm(tf, activeModel || undefined);
      setLocalRes(r);
    } catch (e) {
      setLocalRes({ ok: false, error: String(e), ts: Date.now() / 1000 });
    } finally {
      setLoading(false);
    }
  };

  return (
    <div
      style={{
        border: '1px solid var(--border)',
        background: 'var(--bg-panel)',
        display: 'flex',
        flexDirection: 'column',
        minHeight: 0,
      }}
    >
      <div
        style={{
          ...panelTitleStyle,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 6,
        }}
      >
        <span>AI LOCAL LLM · {info?.provider ? info.provider.toUpperCase() : 'OFFLINE'}</span>
        {info?.available && models.length > 0 && (
          <select
            value={activeModel}
            onChange={(e) => setSelectedModel(e.target.value)}
            style={{
              background: '#111',
              color: 'var(--txt-hi)',
              border: '1px solid var(--border-hi)',
              fontSize: 10,
              padding: '1px 4px',
              fontFamily: 'inherit',
            }}
          >
            {models.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
        )}
      </div>
      <div style={{ padding: '8px 10px', display: 'flex', flexDirection: 'column', gap: 8 }}>
        {info?.available ? (
          <>
            <button
              onClick={handleAsk}
              disabled={loading}
              style={{
                width: '100%',
                padding: '7px 10px',
                background: loading ? 'var(--border)' : 'var(--amber)',
                color: loading ? 'var(--txt-dim)' : '#000',
                border: 'none',
                fontWeight: 700,
                fontSize: 11,
                letterSpacing: '0.6px',
                cursor: loading ? 'wait' : 'pointer',
                fontFamily: 'inherit',
              }}
            >
              {loading
                ? `ĐANG HỎI ${activeModel}...`
                : `⚡ HỎI ${activeModel.toUpperCase()} PHÂN TÍCH KHUNG ${tf.toUpperCase()}`}
            </button>

            {shown ? (
              shown.ok ? (
                <div
                  style={{
                    fontSize: 11.5,
                    lineHeight: 1.5,
                    color: 'var(--txt-hi)',
                    background: 'rgba(255,255,255,0.03)',
                    borderLeft: '3px solid var(--amber)',
                    padding: '8px 10px',
                    maxHeight: 220,
                    overflow: 'auto',
                    whiteSpace: 'pre-wrap',
                  }}
                >
                  <div style={{ fontSize: 10, color: 'var(--txt-dim)', marginBottom: 4 }}>
                    {shown.model} · khung {(shown.tf || tf).toUpperCase()} · {fmtTime(shown.ts)} ({shown.elapsed_sec}s)
                  </div>
                  {shown.text}
                </div>
              ) : (
                <div style={{ color: 'var(--red)', fontSize: 11 }}>{shown.error}</div>
              )
            ) : (
              <div style={{ color: 'var(--txt-dim)', fontSize: 11, lineHeight: 1.45 }}>
                Đã kết nối <strong style={{ color: 'var(--green)' }}>{info.provider}</strong> ({activeModel}). Bấm nút trên bất kỳ lúc nào để AI trên máy bạn đọc nến + chỉ báo + Local ML rồi viết nhận định chi tiết.
              </div>
            )}
          </>
        ) : (
          <div style={{ color: 'var(--txt-dim)', fontSize: 11, lineHeight: 1.45 }}>
            {info?.hint || 'Đang tìm Ollama (11434) hoặc LM Studio (1234)...'}
          </div>
        )}
      </div>
    </div>
  );
}

function WinRatePanel({ stats }: { stats: WinRateStats | null }) {
  if (!stats) {
    return <Empty>Đang khởi tạo bộ chấm điểm...<span className="caret">_</span></Empty>;
  }
  const wrColor =
    stats.win_rate_pct == null
      ? undefined
      : stats.win_rate_pct >= 55
        ? 1
        : stats.win_rate_pct < 48
          ? -1
          : 0;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      <Row
        k="TỶ LỆ ĐÚNG (WIN-RATE)"
        v={stats.win_rate_pct != null ? `${stats.win_rate_pct}%` : 'Chờ nến đóng...'}
        hi
        big
        colored={wrColor}
      />
      <Row
        k="THẮNG / THUA / ĐANG CHỜ"
        v={`${stats.wins} / ${stats.losses} / ${stats.pending}`}
        mono
      />
      <Sep />
      {stats.recent.length === 0 ? (
        <Empty>Sẽ tự ghi nhận & chấm điểm ngay khi có tín hiệu Tăng/Giảm...</Empty>
      ) : (
        <table style={tableStyle}>
          <thead>
            <tr>
              <Th>NẾN 5M</Th>
              <Th>GỢI Ý</Th>
              <Th>THỰC TẾ</Th>
              <Th right>KẾT QUẢ</Th>
            </tr>
          </thead>
          <tbody>
            {stats.recent.slice(0, 15).map((r) => {
              const pColor = r.pred_direction === 'UP' ? 'var(--green)' : 'var(--red)';
              const aColor =
                r.actual_direction === 'UP'
                  ? 'var(--green)'
                  : r.actual_direction === 'DOWN'
                    ? 'var(--red)'
                    : 'var(--txt-dim)';
              const resLabel =
                r.is_win === 1 ? 'ĐÚNG ✓' : r.is_win === 0 ? 'SAI ✗' : 'CHỜ...';
              const resColor =
                r.is_win === 1
                  ? 'var(--green)'
                  : r.is_win === 0
                    ? 'var(--red)'
                    : 'var(--amber)';
              return (
                <tr key={r.window_ts}>
                  <Td dim>{fmtTime(r.window_ts)}</Td>
                  <Td color={pColor} bold>
                    {r.pred_direction === 'UP' ? 'TĂNG' : 'GIẢM'}
                  </Td>
                  <Td color={aColor}>
                    {r.actual_direction === 'UP'
                      ? 'TĂNG'
                      : r.actual_direction === 'DOWN'
                        ? 'GIẢM'
                        : '—'}
                  </Td>
                  <Td right color={resColor} bold>
                    {resLabel}
                  </Td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}

function TopBar({
  time,
  price,
  deltaPct,
  btcEnabled = true,
  ethEnabled = false,
  workspace = 'futures_paper',
  onChangeWorkspace,
  lang = 'en',
  onChangeLang,
  futuresSim,
  futuresLive,
  source,
  err,
  activeBotTrade,
  simWinRate,
  simWins,
  simLosses,
  alertsOn,
  onToggleAlerts,
  onTestAlert,
  onOpenFullReport,
}: {
  time: number;
  price: number | null;
  deltaPct: number | null;
  btcEnabled?: boolean;
  ethEnabled?: boolean;
  workspace?: 'prediction' | 'futures_paper' | 'futures_live';
  onChangeWorkspace?: (w: 'prediction' | 'futures_paper' | 'futures_live') => void;
  lang?: Lang;
  onChangeLang?: (l: Lang) => void;
  futuresSim?: FuturesSimState | null;
  futuresLive?: FuturesLiveState | null;
  source: string;
  err: string | null;
  activeBotTrade: { side: 'UP' | 'DOWN'; stake: number } | null;
  simWinRate: number | null;
  simWins: number;
  simLosses: number;
  alertsOn: boolean;
  onToggleAlerts: () => void;
  onTestAlert: () => void;
  onOpenFullReport: () => void;
}) {
  const t = (k: string) => tr(lang, k);
  const pairBadge = btcEnabled && ethEnabled ? 'BTC + ETH 5M' : ethEnabled ? 'ETH 5M' : 'BTC 5M';
  return (
    <div style={topBarStyle}>
      <img
        src="/aura-logo.jpg"
        alt="Aura Dragon BTC Logo"
        style={{
          width: 24,
          height: 24,
          borderRadius: '50%',
          objectFit: 'cover',
          border: '1px solid var(--amber)',
          boxShadow: '0 0 6px rgba(255, 176, 0, 0.45)',
        }}
      />
      <span style={{ color: 'var(--amber-bright)', fontWeight: 800, fontSize: 13, letterSpacing: '1.2px' }}>
        {t('brand')}
      </span>
      <span
        style={{
          marginLeft: 4,
          padding: '1px 6px',
          border: '1px solid var(--amber)',
          background: 'rgba(255,176,0,0.16)',
          color: 'var(--amber-bright)',
          fontWeight: 800,
          fontSize: 9.5,
          letterSpacing: '0.6px',
        }}
      >
        {t('testBadge')}
      </span>
      <div style={{ display: 'inline-flex', gap: 5, marginLeft: 4 }}>
        <button
          onClick={() => onChangeWorkspace?.('prediction')}
          style={{
            padding: '3px 10px',
            background: workspace === 'prediction' ? 'var(--amber)' : 'transparent',
            color: workspace === 'prediction' ? '#000' : 'var(--txt-dim)',
            border: `1px solid ${workspace === 'prediction' ? 'var(--amber)' : 'var(--border-hi)'}`,
            fontWeight: 800,
            fontSize: 11,
            cursor: 'pointer',
            fontFamily: 'inherit',
          }}
        >
          🎯 {t('navPrediction')} ({pairBadge})
        </button>
        <button
          onClick={() => onChangeWorkspace?.('futures_paper')}
          style={{
            padding: '3px 10px',
            background: workspace === 'futures_paper' ? '#38bdf8' : 'rgba(56,189,248,0.10)',
            color: workspace === 'futures_paper' ? '#000' : '#38bdf8',
            border: '1px solid #38bdf8',
            fontWeight: 800,
            fontSize: 11,
            cursor: 'pointer',
            fontFamily: 'inherit',
          }}
        >
          🧪 {t('navPaper')}{futuresSim?.running ? ' ●' : ''} (${(futuresSim?.equity ?? 12).toFixed(0)})
        </button>
        <button
          onClick={() => {
            onChangeWorkspace?.('futures_live');
            syncFuturesLive().catch(() => {});
          }}
          style={{
            padding: '3px 11px',
            background: workspace === 'futures_live' ? 'var(--red)' : 'rgba(255,48,48,0.14)',
            color: workspace === 'futures_live' ? '#fff' : '#ff6b6b',
            border: '1px solid var(--red)',
            fontWeight: 900,
            fontSize: 11,
            cursor: 'pointer',
            fontFamily: 'inherit',
            letterSpacing: '0.4px',
          }}
        >
          💵 {t('navLive')}{futuresLive?.auto_enabled ? ' ●' : ''} (${(futuresLive?.wallet_balance ?? 0).toFixed(2)})
        </button>
      </div>
      {/* 5-LANGUAGE SWITCHER (EN Default · ZH · VI · RU · KO) */}
      <div
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: 2,
          marginLeft: 8,
          padding: '1px 3px',
          border: '1px solid var(--border-hi)',
          background: '#05070a',
        }}
        title="Language / 语言 / Ngôn ngữ / Язык / 언어"
      >
        <span style={{ fontSize: 10, padding: '0 3px', color: 'var(--txt-dim)' }}>🌐</span>
        {LANG_OPTIONS.map((opt) => (
          <button
            key={opt.code}
            onClick={() => onChangeLang?.(opt.code)}
            title={opt.native}
            style={{
              padding: '2px 5px',
              background: lang === opt.code ? 'var(--amber)' : 'transparent',
              color: lang === opt.code ? '#000' : 'var(--txt-dim)',
              border: 'none',
              fontWeight: lang === opt.code ? 900 : 600,
              fontSize: 9.5,
              cursor: 'pointer',
              fontFamily: 'inherit',
            }}
          >
            {opt.label}
          </button>
        ))}
      </div>
      <span
        style={{
          padding: '1px 7px',
          border: '1px solid var(--green)',
          background: '#001a0d',
          color: 'var(--green)',
          fontWeight: 700,
          letterSpacing: '0.8px',
          fontSize: 10,
        }}
      >
        AI TRAINING 24H
      </span>
      {activeBotTrade && (
        <span
          className={activeBotTrade.side === 'UP' ? 'bot-pick-up' : 'bot-pick-down'}
          style={{
            marginLeft: 8,
            padding: '1px 9px',
            border: `1px solid ${activeBotTrade.side === 'UP' ? 'var(--green)' : 'var(--red)'}`,
            color: activeBotTrade.side === 'UP' ? 'var(--green)' : 'var(--red)',
            fontWeight: 800,
            fontSize: 10.5,
            letterSpacing: '0.5px',
          }}
        >
          🤖 {activeBotTrade.side === 'UP' ? '▲ TĂNG' : '▼ GIẢM'} ${activeBotTrade.stake}
        </span>
      )}
      {simWinRate != null && (
        <span
          style={{
            marginLeft: 8,
            padding: '1px 7px',
            border: `1px solid ${simWinRate >= 55.6 ? 'var(--green)' : 'var(--red)'}`,
            color: simWinRate >= 55.6 ? 'var(--green)' : 'var(--red)',
            fontWeight: 700,
            fontSize: 10,
          }}
        >
          WR: {simWinRate}% ({simWins}W/{simLosses}L)
        </span>
      )}
      <button
        onClick={onToggleAlerts}
        style={{
          marginLeft: 8,
          padding: '2px 8px',
          border: `1px solid ${alertsOn ? 'var(--green)' : 'var(--border-hi)'}`,
          background: alertsOn ? '#001a0d' : 'transparent',
          color: alertsOn ? 'var(--green)' : 'var(--txt-dim)',
          fontWeight: 700,
          fontSize: 10,
          cursor: 'pointer',
          fontFamily: 'inherit',
        }}
      >
        {alertsOn ? `🔔 ${t('alertsOn')}` : `🔕 ${t('alertsOff')}`}
      </button>
      <button
        onClick={onTestAlert}
        title="Test alert sound"
        style={{
          marginLeft: 4,
          padding: '2px 6px',
          border: '1px solid var(--border-hi)',
          background: 'transparent',
          color: 'var(--txt-dim)',
          fontWeight: 700,
          fontSize: 10,
          cursor: 'pointer',
          fontFamily: 'inherit',
        }}
      >
        🔊 {t('testBtn')}
      </button>
      <button
        onClick={async () => {
          try {
            await fetch('/api/tray/launch', { method: 'POST' });
            alert('Aura minimized to Windows system tray.');
          } catch {
            alert('Run Aura_Tray.vbs in the project folder to launch system tray mode.');
          }
        }}
        title="Minimize Aura to system tray"
        style={{
          marginLeft: 6,
          padding: '2px 8px',
          border: '1px solid var(--blue)',
          background: 'rgba(78, 192, 255, 0.12)',
          color: 'var(--blue)',
          fontWeight: 700,
          fontSize: 10,
          cursor: 'pointer',
          fontFamily: 'inherit',
        }}
      >
        🗕 {t('trayBtn')}
      </button>
      <button
        onClick={onOpenFullReport}
        style={{
          marginLeft: 8,
          padding: '2px 9px',
          border: '1px solid var(--amber)',
          background: 'rgba(255, 176, 0, 0.14)',
          color: 'var(--amber)',
          fontWeight: 700,
          fontSize: 10,
          cursor: 'pointer',
          fontFamily: 'inherit',
          letterSpacing: '0.5px',
        }}
      >
        ⛶ {t('fullScreenBtn')}
      </button>
      <span style={spacer} />
      {price != null && (
        <span style={{ color: (deltaPct ?? 0) >= 0 ? 'var(--green)' : 'var(--red)', fontWeight: 700 }}>
          BTC ${price.toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 })}
        </span>
      )}
      <span style={{ color: 'var(--txt-dim)', margin: '0 12px' }}>|</span>
      <span style={{ color: 'var(--txt-dim)' }}>{source}</span>
      <span style={{ color: 'var(--txt-dim)', margin: '0 12px' }}>|</span>
      <span style={{ color: err ? 'var(--red)' : 'var(--green)' }}>
        ● {err ? 'API ERR' : 'LIVE'}
      </span>
      <span style={spacer} />
      <span style={{ color: 'var(--txt)' }}>{fmtTime(time)}</span>
    </div>
  );
}

function FullReportModal({
  analysis,
  tf,
  onChangeTf,
  tRem,
  llmInfo,
  llmResult,
  sim,
  onClose,
}: {
  analysis: AssistantAnalysis | null;
  tf: '1m' | '5m';
  onChangeTf: (tf: '1m' | '5m') => void;
  tRem: number;
  llmInfo: LocalLLMInfo | null;
  llmResult: LocalLLMResult | null;
  sim: SimState | null;
  onClose: () => void;
}) {
  const council = analysis?.council ?? null;
  const factors = analysis?.factors ?? [];

  return (
    <div
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 9999,
        background: '#080a0c',
        display: 'flex',
        flexDirection: 'column',
        overflow: 'hidden',
      }}
    >
      {/* Modal Header */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 14,
          padding: '10px 20px',
          borderBottom: '1px solid var(--border-hi)',
          background: 'var(--bg-panel)',
          fontSize: 13,
        }}
      >
        <span style={{ color: 'var(--amber)', fontWeight: 700, fontSize: 15, letterSpacing: '0.8px' }}>
          BÁO CÁO PHÂN TÍCH BTC REALTIME · FULL MÀN HÌNH
        </span>
        <div style={{ display: 'flex', gap: 6 }}>
          {(['1m', '5m'] as const).map((t) => (
            <button
              key={t}
              onClick={() => onChangeTf(t)}
              style={{
                padding: '3px 12px',
                background: tf === t ? 'var(--amber)' : 'transparent',
                color: tf === t ? '#000' : 'var(--txt-dim)',
                border: `1px solid ${tf === t ? 'var(--amber)' : 'var(--border-hi)'}`,
                fontWeight: 700,
                fontSize: 12,
                cursor: 'pointer',
                fontFamily: 'inherit',
              }}
            >
              KHUNG {t.toUpperCase()}
            </button>
          ))}
        </div>
        <span style={spacer} />
        <span style={{ color: 'var(--txt-hi)', fontWeight: 700, fontSize: 15 }}>
          BTC ${analysis?.price != null ? analysis.price.toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 }) : '—'}
        </span>
        <span style={{ color: (analysis?.delta_usd ?? 0) >= 0 ? 'var(--green)' : 'var(--red)', fontWeight: 700 }}>
          ({(analysis?.delta_usd ?? 0) >= 0 ? '+' : ''}{(analysis?.delta_usd ?? 0).toFixed(1)}$ · {(analysis?.delta_pct ?? 0) >= 0 ? '+' : ''}{(analysis?.delta_pct ?? 0).toFixed(3)}%)
        </span>
        <span style={{ color: 'var(--txt-dim)' }}>|</span>
        <span style={{ color: tRem < 45 ? 'var(--red)' : 'var(--green)', fontWeight: 700 }}>
          Còn {fmtDur(tRem)}
        </span>
        <span style={{ color: 'var(--txt-dim)' }}>|</span>
        <span style={{ color: 'var(--txt)' }}>
          Ví giả lập: <strong style={{ color: 'var(--txt-hi)' }}>${(sim?.balance ?? 1000).toFixed(2)}</strong>
        </span>
        <button
          onClick={onClose}
          style={{
            marginLeft: 10,
            padding: '4px 14px',
            background: '#2a0b0b',
            color: 'var(--red)',
            border: '1px solid var(--red)',
            fontWeight: 700,
            fontSize: 12,
            cursor: 'pointer',
            fontFamily: 'inherit',
          }}
        >
          ✕ ĐÓNG (ESC)
        </button>
      </div>

      {/* Scrollable Fullscreen Report Content */}
      <div
        style={{
          flex: 1,
          overflow: 'auto',
          padding: '18px 28px',
          maxWidth: 1440,
          width: '100%',
          margin: '0 auto',
          display: 'flex',
          flexDirection: 'column',
          gap: 18,
          fontSize: 14,
        }}
      >
        {/* Section 1: Main Verdict */}
        <div style={{ border: '1px solid var(--border-hi)', background: 'var(--bg-panel)' }}>
          <div style={{ ...panelTitleStyle, fontSize: 12, padding: '6px 14px' }}>
            1. NHẬN ĐỊNH TỔNG HỢP · KHUNG {tf.toUpperCase()}
          </div>
          <div style={{ padding: '12px 16px' }}>
            <AssistantBanner analysis={analysis} />
          </div>
        </div>

        {/* Section 2: 5-Bot Council */}
        <div style={{ border: '1px solid var(--border-hi)', background: 'var(--bg-panel)' }}>
          <div style={{ ...panelTitleStyle, fontSize: 12, padding: '6px 14px' }}>
            2. HỘI ĐỒNG 5 BOT ĐỘC LẬP &amp; TỶ LỆ WIN-RATE 5M
          </div>
          <div style={{ padding: '12px 16px', fontSize: 13 }}>
            <CouncilPanel council={council} />
          </div>
        </div>

        {/* Section 3: Local LLM Deep Analysis */}
        <div style={{ border: '1px solid var(--border-hi)', background: 'var(--bg-panel)' }}>
          <div style={{ ...panelTitleStyle, fontSize: 12, padding: '6px 14px' }}>
            3. PHÂN TÍCH CHUYÊN SÂU TỪ AI LOCAL (OLLAMA)
          </div>
          <div style={{ padding: '12px 16px' }}>
            <LocalLlmPanel info={llmInfo} latestResult={llmResult} tf={tf} />
          </div>
        </div>

        {/* Section 4: Detailed Factors */}
        <div style={{ border: '1px solid var(--border-hi)', background: 'var(--bg-panel)' }}>
          <div style={{ ...panelTitleStyle, fontSize: 12, padding: '6px 14px' }}>
            4. CHI TIẾT TỪNG CHỈ BÁO KỸ THUẬT &amp; SỔ LỆNH
          </div>
          <div style={{ padding: '12px 16px', fontSize: 13 }}>
            <FactorsTable factors={factors} />
          </div>
        </div>
      </div>
    </div>
  );
}

function BottomBar({ state }: { state: State | null }) {
  const errs = state?.errors || {};
  const errKeys = Object.keys(errs);
  return (
    <div style={bottomBarStyle}>
      <span style={{ color: 'var(--txt-dim)' }}>CẬP NHẬT MỖI 2 GIÂY · CHỈ PHÂN TÍCH THAM KHẢO</span>
      <span style={{ color: 'var(--txt-dim)', margin: '0 12px' }}>·</span>
      <span style={{ color: 'var(--txt-dim)' }}>
        LỊCH SỬ TÍN HIỆU: {state?.assistant_history?.length ?? 0}
      </span>
      <span style={spacer} />
      {errKeys.length > 0 && (
        <span style={{ color: 'var(--amber)' }}>CẢNH BÁO NGUỒN: {errKeys.join(', ')}</span>
      )}
    </div>
  );
}

function Panel({
  title,
  children,
  flex,
}: {
  title: string;
  children: ReactNode;
  flex?: boolean;
}) {
  return (
    <div
      style={{
        border: '1px solid var(--border)',
        background: 'var(--bg-panel)',
        display: 'flex',
        flexDirection: 'column',
        flex: flex ? 1 : 'unset',
        minHeight: 0,
      }}
    >
      <div style={panelTitleStyle}>{title}</div>
      <div style={{ padding: '6px 10px', flex: flex ? 1 : 'unset', overflow: 'auto' }}>
        {children}
      </div>
    </div>
  );
}

function Row({
  k,
  v,
  hi,
  big,
  dim,
  mono,
  colored,
}: {
  k: string;
  v: ReactNode;
  hi?: boolean;
  big?: boolean;
  dim?: boolean;
  mono?: boolean;
  colored?: number | null;
}) {
  let color: string = hi ? 'var(--txt-hi)' : dim ? 'var(--txt-dim)' : 'var(--txt)';
  if (typeof colored === 'number') {
    color = colored > 0 ? 'var(--green)' : colored < 0 ? 'var(--red)' : color;
  }
  return (
    <div style={{ display: 'flex', justifyContent: 'space-between', padding: '2px 0' }}>
      <span style={{ color: 'var(--txt-dim)', letterSpacing: '0.4px' }}>{k}</span>
      <span
        style={{
          color,
          fontFamily: mono ? 'inherit' : undefined,
          fontSize: big ? 16 : undefined,
          fontWeight: big ? 700 : 500,
        }}
      >
        {v}
      </span>
    </div>
  );
}

function Sep() {
  return <div style={{ height: 1, background: 'var(--border)', margin: '4px 0' }} />;
}

function BookView({ label, book }: { label: string; book: Book | null | undefined }) {
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: 10,
        padding: '3px 0',
        borderTop: '1px dashed var(--border)',
      }}
    >
      <span style={{ color: 'var(--txt-hi)', width: 36, fontWeight: 700 }}>{label}</span>
      <span style={{ color: 'var(--txt-dim)' }}>bid</span>
      <span style={{ color: 'var(--green)' }}>{fmtPx(book?.best_bid)}</span>
      <span style={{ color: 'var(--txt-dim)' }}>×{fmtNum(book?.bid_size, 0)}</span>
      <span style={spacer} />
      <span style={{ color: 'var(--txt-dim)' }}>ask</span>
      <span style={{ color: 'var(--amber-bright)', fontWeight: 700 }}>{fmtPx(book?.best_ask)}</span>
      <span style={{ color: 'var(--txt-dim)' }}>×{fmtNum(book?.ask_size, 0)}</span>
    </div>
  );
}

function Th({ children, right }: { children: ReactNode; right?: boolean }) {
  return (
    <th
      style={{
        textAlign: right ? 'right' : 'left',
        padding: '4px 8px',
        color: 'var(--txt-dim)',
        fontWeight: 400,
        borderBottom: '1px solid var(--border)',
        fontSize: 10,
        letterSpacing: '0.8px',
        position: 'sticky',
        top: 0,
        background: 'var(--bg-panel)',
      }}
    >
      {children}
    </th>
  );
}

function Td({
  children,
  right,
  dim,
  color,
  bold,
  wrap,
}: {
  children: ReactNode;
  right?: boolean;
  dim?: boolean;
  color?: string;
  bold?: boolean;
  wrap?: boolean;
}) {
  return (
    <td
      style={{
        textAlign: right ? 'right' : 'left',
        padding: '4px 8px',
        color: color || (dim ? 'var(--txt-dim)' : 'var(--txt)'),
        fontWeight: bold ? 700 : 400,
        borderBottom: '1px solid rgba(255,255,255,0.03)',
        whiteSpace: wrap ? 'normal' : 'nowrap',
        wordBreak: wrap ? 'break-word' : undefined,
        lineHeight: wrap ? 1.4 : undefined,
      }}
    >
      {children}
    </td>
  );
}

function Empty({ children }: { children: ReactNode }) {
  return <div style={{ color: 'var(--txt-dim)', padding: '8px 4px' }}>{children}</div>;
}

const shellStyle: CSSProperties = {
  minHeight: '100vh',
  display: 'flex',
  flexDirection: 'column',
};
const topBarStyle: CSSProperties = {
  display: 'flex',
  flexWrap: 'wrap',
  alignItems: 'center',
  gap: 6,
  padding: '5px 12px',
  borderBottom: '1px solid var(--border-hi)',
  background: 'var(--bg-panel)',
  fontSize: 11,
  letterSpacing: '0.4px',
};
const bottomBarStyle: CSSProperties = {
  display: 'flex',
  flexWrap: 'wrap',
  alignItems: 'center',
  gap: 6,
  padding: '4px 12px',
  borderTop: '1px solid var(--border-hi)',
  background: 'var(--bg-panel)',
  fontSize: 10,
  letterSpacing: '0.4px',
  marginTop: 'auto',
};
const colStack: CSSProperties = { display: 'flex', flexDirection: 'column', gap: 8, minWidth: 0 };
const panelTitleStyle: CSSProperties = {
  background: 'var(--border)',
  color: 'var(--amber)',
  padding: '4px 10px',
  fontSize: 10,
  letterSpacing: '1.1px',
  fontWeight: 600,
};
const spacer: CSSProperties = { flex: 1 };
const tableStyle: CSSProperties = { width: '100%', borderCollapse: 'collapse', fontSize: 11 };
