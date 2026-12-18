import { useEffect, useState } from 'react';
import { fetchState } from './api';
import { FuturesWorkspace } from './components/FuturesWorkspace';
import { TopBar } from './components/TopBar';
import { loadSavedLang, saveLang } from './i18n';
import type { Lang } from './i18n';
import type { State } from './types';

const POLL_MS = 2000;

export default function App() {
  const [state, setState] = useState<State | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [now, setNow] = useState<number>(Date.now() / 1000);
  const [mode, setMode] = useState<'paper' | 'live'>('paper');
  const [lang, setLang] = useState<Lang>(() => loadSavedLang());

  const handleChangeLang = (next: Lang) => {
    setLang(next);
    saveLang(next);
  };

  useEffect(() => {
    let alive = true;
    const poll = async () => {
      try {
        const s = await fetchState();
        if (!alive) return;
        setState(s);
        setErr(null);
      } catch (e) {
        if (!alive) return;
        setErr(e instanceof Error ? e.message : 'API error');
      }
    };
    poll();
    const id = window.setInterval(poll, POLL_MS);
    const clockId = window.setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => {
      alive = false;
      window.clearInterval(id);
      window.clearInterval(clockId);
    };
  }, []);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100vh', background: 'var(--bg)', color: 'var(--txt)' }}>
      <TopBar
        time={now}
        btcPrice={state?.btc_price ?? null}
        btcDeltaPct={state?.btc_delta_pct ?? null}
        mode={mode}
        onChangeMode={setMode}
        lang={lang}
        onChangeLang={handleChangeLang}
        futuresSim={state?.futures_sim ?? null}
        futuresLive={state?.futures_live ?? null}
        err={err}
      />
      <FuturesWorkspace
        fs={state?.futures_sim ?? null}
        fl={state?.futures_live ?? null}
        mode={mode}
        lang={lang}
        onChangeMode={setMode}
      />
    </div>
  );
}
