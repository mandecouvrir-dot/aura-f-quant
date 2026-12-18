import { syncFuturesLive } from '../api';
import { fmtTime } from '../format';
import { LANG_OPTIONS, tr } from '../i18n';
import type { Lang } from '../i18n';
import type { FuturesLiveState, FuturesSimState } from '../types';

export function TopBar({
  time,
  btcPrice,
  btcDeltaPct,
  mode,
  onChangeMode,
  lang,
  onChangeLang,
  futuresSim,
  futuresLive,
  err,
}: {
  time: number;
  btcPrice: number | null;
  btcDeltaPct: number | null;
  mode: 'paper' | 'live';
  onChangeMode: (m: 'paper' | 'live') => void;
  lang: Lang;
  onChangeLang: (l: Lang) => void;
  futuresSim: FuturesSimState | null;
  futuresLive: FuturesLiveState | null;
  err: string | null;
}) {
  const t = (k: string) => tr(lang, k);
  return (
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: 8,
        padding: '6px 12px',
        background: '#090c10',
        borderBottom: '1px solid var(--border)',
        flexWrap: 'wrap',
        fontSize: 11,
      }}
    >
      <img
        src="/aura-logo.jpg"
        alt="Aura F Logo"
        style={{
          width: 24,
          height: 24,
          borderRadius: '50%',
          objectFit: 'cover',
          border: '1px solid var(--amber)',
        }}
      />
      <span style={{ color: 'var(--amber-bright)', fontWeight: 800, fontSize: 13, letterSpacing: '1.1px' }}>
        {t('brand')}
      </span>
      <span
        style={{
          padding: '1px 6px',
          border: '1px solid var(--amber)',
          background: 'rgba(255,176,0,0.16)',
          color: 'var(--amber-bright)',
          fontWeight: 800,
          fontSize: 9.5,
        }}
      >
        {t('testBadge')}
      </span>

      <div style={{ display: 'inline-flex', gap: 5, marginLeft: 4 }}>
        <button
          onClick={() => onChangeMode('paper')}
          style={{
            padding: '3px 10px',
            background: mode === 'paper' ? '#38bdf8' : 'rgba(56,189,248,0.10)',
            color: mode === 'paper' ? '#000' : '#38bdf8',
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
            onChangeMode('live');
            syncFuturesLive().catch(() => {});
          }}
          style={{
            padding: '3px 11px',
            background: mode === 'live' ? 'var(--red)' : 'rgba(255,48,48,0.14)',
            color: mode === 'live' ? '#fff' : '#ff6b6b',
            border: '1px solid var(--red)',
            fontWeight: 900,
            fontSize: 11,
            cursor: 'pointer',
            fontFamily: 'inherit',
          }}
        >
          💵 {t('navLive')}{futuresLive?.auto_enabled ? ' ●' : ''} (${(futuresLive?.wallet_balance ?? 0).toFixed(2)})
        </button>
      </div>

      <div
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: 2,
          marginLeft: 6,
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
            onClick={() => onChangeLang(opt.code)}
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

      <span style={{ flex: 1 }} />
      {btcPrice != null && (
        <span style={{ color: (btcDeltaPct ?? 0) >= 0 ? 'var(--green)' : 'var(--red)', fontWeight: 700, fontFamily: 'var(--mono)' }}>
          BTC ${btcPrice.toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 })}
        </span>
      )}
      <span style={{ color: err ? 'var(--red)' : 'var(--green)', fontWeight: 700 }}>
        ● {err ? 'API ERR' : 'LIVE'}
      </span>
      <span style={{ color: 'var(--txt-dim)', fontFamily: 'var(--mono)' }}>{fmtTime(time)}</span>
    </div>
  );
}
