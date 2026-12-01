import { useState } from 'react';

const MIN_EVIDENCE = 20;

const box = { border: '1px solid var(--border-color, rgba(255,255,255,0.1))', borderRadius: 10, padding: '12px 14px', marginTop: 16 };
const h = { margin: 0, fontSize: '0.88rem', fontWeight: 600, color: 'var(--text-main)' };
const sub = { fontSize: '0.74rem', color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' };
const li = { fontSize: '0.8rem', margin: '4px 0', color: 'var(--text-main)' };

function List({ title, items, tone, render }) {
  if (!items || !items.length) return null;
  return (
    <div style={{ marginTop: 10 }}>
      <div style={{ ...sub, color: tone, textTransform: 'uppercase', letterSpacing: '0.04em' }}>{title} ({items.length})</div>
      <ul style={{ margin: '4px 0 0', paddingLeft: 18 }}>
        {items.map((x, i) => <li key={i} style={li}>{render ? render(x) : x}</li>)}
      </ul>
    </div>
  );
}

/** Evidence & Risk for one job: what your CV can prove, what it cannot, and what could block the application. */
export default function EvidenceRiskPanel({ panel, onConfirm }) {
  const [open, setOpen] = useState(true);
  const [editing, setEditing] = useState(null);   // the missing skill being confirmed
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  if (!panel || (!panel.keywords_found?.length && !panel.keywords_missing?.length && !panel.risks?.length)) return null;
  const ev = panel.evidence || {};
  return (
    <section style={box} aria-label="Evidence and risk" data-testid="evidence-risk">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
        style={{ all: 'unset', cursor: 'pointer', display: 'flex', width: '100%', justifyContent: 'space-between', alignItems: 'center' }}>
        <h3 style={h}>Evidence &amp; Risk</h3>
        <span style={sub}>{panel.coverage} requirements evidenced {open ? '▾' : '▸'}</span>
      </button>
      {open && (
        <>
          <List title="Risks" tone="#F87171" items={panel.risks} />
          <List title="Evidenced in your CV" tone="#34D399" items={panel.keywords_found}
            render={(t) => <><strong>{t}</strong>{ev[t] && <span style={{ color: 'var(--text-muted)' }}> — {ev[t]}</span>}</>} />
          <List title="No evidence (never added to a tailored CV)" tone="#FBBF24" items={panel.keywords_missing}
            render={(t) => (
              <>
                {t}{' '}
                {onConfirm && editing !== t && (
                  <button type="button" className="btn-link" style={{ fontSize: '0.74rem', marginLeft: 6 }}
                    onClick={() => { setEditing(t); setText(''); setError(''); }}>I have this</button>
                )}
                {editing === t && (
                  <div style={{ marginTop: 6 }}>
                    <div style={{ ...sub, marginBottom: 4 }}>Only if it is true. Say where you used it, in your own words. It is kept as your evidence and is not printed on the CV.</div>
                    <textarea value={text} rows={2} maxLength={500} onChange={(e) => setText(e.target.value)} aria-label={`Where you used ${t}`}
                      style={{ width: '100%', fontSize: '0.8rem' }} />
                    {error && <div role="alert" style={{ ...sub, color: '#F87171' }}>{error}</div>}
                    <button type="button" disabled={busy || text.trim().length < MIN_EVIDENCE} style={{ marginRight: 8 }}
                      onClick={async () => {
                        setBusy(true); setError('');
                        const res = await onConfirm(t, text.trim());
                        setBusy(false);
                        if (res && res.ok) setEditing(null); else setError((res && res.error) || 'Could not save.');
                      }}>{busy ? 'Saving…' : 'Confirm'}</button>
                    <button type="button" onClick={() => setEditing(null)}>Cancel</button>
                  </div>
                )}
              </>
            )} />
          <List title="Alias matches" tone="var(--text-muted)" items={panel.alias_matches} />
        </>
      )}
    </section>
  );
}
