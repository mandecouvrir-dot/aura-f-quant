import type { CSSProperties, ReactNode } from 'react';
import type { BotCouncil } from '../types';

export const panelTitleStyle: CSSProperties = {
  padding: '5px 9px',
  background: '#0d1117',
  borderBottom: '1px solid var(--border)',
  fontSize: 10.5,
  fontWeight: 800,
  letterSpacing: '0.6px',
  color: 'var(--amber-bright)',
};

export const tableStyle: CSSProperties = {
  width: '100%',
  borderCollapse: 'collapse',
  fontSize: 10.5,
  fontFamily: 'var(--mono)',
};

export const inpStyle: CSSProperties = {
  width: '100%',
  marginTop: 3,
  padding: '4px 6px',
  background: '#05070a',
  border: '1px solid var(--border-hi)',
  color: 'var(--txt-hi)',
  fontSize: 11,
  fontFamily: 'var(--mono)',
  boxSizing: 'border-box',
};

export function Panel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div style={{ border: '1px solid var(--border)', background: 'var(--bg-panel)', display: 'flex', flexDirection: 'column' }}>
      <div style={panelTitleStyle}>{title}</div>
      <div style={{ padding: '8px 9px' }}>{children}</div>
    </div>
  );
}

export function Row({
  k,
  v,
  mono,
  hi,
  dim,
  colored,
}: {
  k: string;
  v: string;
  mono?: boolean;
  hi?: boolean;
  dim?: boolean;
  colored?: number;
}) {
  const color =
    colored != null
      ? colored > 0
        ? 'var(--green)'
        : colored < 0
          ? 'var(--red)'
          : 'var(--txt)'
      : hi
        ? 'var(--txt-hi)'
        : dim
          ? 'var(--txt-dim)'
          : 'var(--txt)';
  return (
    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '3px 0', borderBottom: '1px dashed rgba(255,255,255,0.06)', fontSize: 10.5 }}>
      <span style={{ color: 'var(--txt-dim)' }}>{k}</span>
      <span style={{ color, fontWeight: hi || colored != null ? 800 : 600, fontFamily: mono ? 'var(--mono)' : 'inherit' }}>{v}</span>
    </div>
  );
}

export function Th({ children, right }: { children: ReactNode; right?: boolean }) {
  return (
    <th style={{ textAlign: right ? 'right' : 'left', padding: '4px 5px', borderBottom: '1px solid var(--border)', color: 'var(--txt-dim)', fontWeight: 700, fontSize: 9.5 }}>
      {children}
    </th>
  );
}

export function Td({ children, right, bold, dim, color }: { children: ReactNode; right?: boolean; bold?: boolean; dim?: boolean; color?: string }) {
  return (
    <td style={{ textAlign: right ? 'right' : 'left', padding: '4px 5px', borderBottom: '1px solid rgba(255,255,255,0.04)', fontWeight: bold ? 800 : 500, color: color ?? (dim ? 'var(--txt-dim)' : 'var(--txt)') }}>
      {children}
    </td>
  );
}

export function CouncilPanel({ council }: { council: BotCouncil | null }) {
  if (!council || !council.bots?.length) {
    return <div style={{ fontSize: 11, color: 'var(--txt-dim)', padding: '6px 2px' }}>Waiting for signal council...</div>;
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10, color: 'var(--txt-dim)', paddingBottom: 4, borderBottom: '1px solid var(--border)' }}>
        <span>{council.regime_label}</span>
        <span style={{ fontFamily: 'var(--mono)', fontWeight: 800 }}>
          <span style={{ color: 'var(--green)' }}>▲{council.up_votes}</span>{' '}
          <span style={{ color: 'var(--red)' }}>▼{council.down_votes}</span>{' '}
          <span style={{ color: 'var(--amber)' }}>●{council.neutral_votes}</span>
        </span>
      </div>
      {council.bots.map((b) => {
        const col = b.direction === 'UP' ? 'var(--green)' : b.direction === 'DOWN' ? 'var(--red)' : 'var(--amber-bright)';
        return (
          <div key={b.id} style={{ padding: '5px 7px', background: '#05070a', borderLeft: `2px solid ${col}`, border: '1px solid var(--border)' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 10, fontWeight: 800 }}>
              <span style={{ color: 'var(--txt-hi)' }}>{b.name}</span>
              <span style={{ color: col }}>{b.direction === 'UP' ? '▲ LONG' : b.direction === 'DOWN' ? '▼ SHORT' : '● FLAT'}</span>
            </div>
            <div style={{ fontSize: 9.5, color: 'var(--txt-dim)', marginTop: 2 }}>{b.reason}</div>
          </div>
        );
      })}
    </div>
  );
}
