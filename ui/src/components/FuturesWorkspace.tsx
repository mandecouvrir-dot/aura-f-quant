import { useEffect, useRef, useState } from 'react';
import type { CSSProperties } from 'react';
import {
  closeFuturesLivePosition,
  closeFuturesSimTrade,
  emergencyStopFuturesLive,
  resetFuturesSim,
  syncFuturesLive,
  toggleFuturesLive,
  toggleFuturesSim,
  updateFuturesLiveConfig,
  updateFuturesSimConfig,
} from '../api';
import { fmtTime } from '../format';
import { tr } from '../i18n';
import type { Lang } from '../i18n';
import type { FuturesLiveState, FuturesSimState } from '../types';
import { CouncilPanel, Panel, Row, Td, Th, panelTitleStyle, tableStyle } from './Primitives';

export function FuturesWorkspace({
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
  onBackToPrediction?: () => void;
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
      setTargetEqStr(String(lc.target_equity_usd ?? 200));
      setMaxLossPct(lc.max_loss_pct ?? 30);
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

