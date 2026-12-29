'use client';

import { useRef, useState } from 'react';
import { api } from '@/lib/api';
import { USES_CODES } from '@/lib/auth';
import type { Level, Settings } from '@/lib/types';
import { LEVELS } from '@/lib/words';
import { People } from './People';
import { useSession } from './Shell';

export function SettingsView() {
  const { me, settings, setSettings, refreshSettings } = useSession();
  const [error, setError] = useState('');
  const [picked, setPicked] = useState<Level | null>(null); // nothing changes until Save, so arrow keys are safe
  const level = picked ?? settings.automation_level;
  const busy = useRef(false); // not `disabled`: disabling a focused control drops keyboard focus
  const confirm = useRef<HTMLDialogElement>(null);
  const admin = me.role === 'admin';

  async function save(change: Partial<Settings>) {
    if (busy.current) return;
    busy.current = true;
    setError('');
    try {
      setSettings(await api<Settings>('/v1/settings', 'PUT', { ...settings, ...change }));
    } catch (err) {
      setError(`Not saved. ${(err as Error).message}`);
      await refreshSettings().catch(() => {});
    }
    busy.current = false;
  }

  return (
    <div className="narrow">
      <h1>Settings</h1>
      {!admin && <p className="notice">Read-only: only an admin can change these.</p>}
      {error && <p role="alert" className="notice bad">{error}</p>}
      <fieldset disabled={!admin} className="levels">
        <legend>Automation level</legend>
        {(Object.keys(LEVELS) as Level[]).map((l) => (
          <label key={l}>
            <input type="radio" name="level" checked={level === l} onChange={() => setPicked(l)} />
            <span><strong>{LEVELS[l][0]}</strong><span className="muted">{LEVELS[l][1]}</span></span>
          </label>
        ))}
      </fieldset>
      {admin && level !== settings.automation_level && (
        <p className="buttons">
          <button className="primary" onClick={() => void save({ automation_level: level }).then(() => setPicked(null))}>Save level: {LEVELS[level][0]}</button>
          <button onClick={() => setPicked(null)}>Cancel</button>
        </p>
      )}
      <section aria-labelledby="kill">
        <h2 id="kill">Kill switch</h2>
        <p>{settings.kill_switch ? 'On. Every case waits for a person and no refund is sent.' : 'Off. Turning it on stops all refunds, whatever the level.'}</p>
        <button disabled={!admin} className={settings.kill_switch ? '' : 'danger'} onClick={() => confirm.current?.showModal()}>
          {settings.kill_switch ? 'Turn kill switch off' : 'Turn kill switch on'}
        </button>
      </section>
      {admin && USES_CODES && <People />}
      <dialog ref={confirm} aria-labelledby="sure">
        <h2 id="sure">{settings.kill_switch ? 'Turn the kill switch off?' : 'Turn the kill switch on?'}</h2>
        <p>{settings.kill_switch
          ? `Cases will again follow the ${LEVELS[settings.automation_level][0]} level.`
          : 'No refund will be sent, even an approved one, until it is turned off.'}</p>
        <form method="dialog" className="buttons">
          {/* Cancel comes first so the dialog opens on it. */}
          <button>Cancel</button>
          <button className="danger" onClick={() => void save({ kill_switch: !settings.kill_switch })}>Confirm</button>
        </form>
      </dialog>
    </div>
  );
}
