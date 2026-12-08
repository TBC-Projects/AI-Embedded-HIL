import { useState } from 'react';
import { previewCommitMessage, previewRunName, slugDescription } from './steps';
import { Dialog, Icon } from './ui';

// Names are typed for every action and never remembered: many club members share
// computers and branches, and each run must be credited to whoever really made it.

function NameField({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return <label className="field">Your name
    <input value={value} onChange={event => onChange(event.target.value)} placeholder="e.g. avery" maxLength={60} autoFocus required autoComplete="off" />
  </label>;
}

function DialogError({ error }: { error: string }) {
  return error ? <p className="dialog-error" role="alert">{error}</p> : null;
}

export function NewRunDialog({ busy, error, onSubmit, onClose, title = 'New run', action = 'Start run', when }: {
  busy: boolean; error: string; onSubmit: (creator: string, description: string) => void; onClose: () => void;
  title?: string; action?: string; when?: Date;
}) {
  const [creator, setCreator] = useState('');
  const [description, setDescription] = useState('');
  const ready = creator.trim() && description.trim() && !busy;
  return <Dialog title={title} onClose={onClose} busy={busy}
    description="A run gets its own folder in runs/ with its files, builds, QEMU logs and conversation.">
    <form onSubmit={event => { event.preventDefault(); if (ready) onSubmit(creator.trim(), description.trim()); }}>
      <NameField value={creator} onChange={setCreator} />
      <label className="field">Short description
        <input value={description} onChange={event => setDescription(event.target.value)} placeholder="e.g. uart hello" maxLength={200} required autoComplete="off" />
        <span className="field-hint">1 to 6 words</span>
      </label>
      <div className="preview" aria-label="Folder name">runs/{previewRunName(creator, description, when)}/</div>
      <DialogError error={error} />
      <div className="modal-actions">
        <button type="button" className="btn ghost" onClick={onClose} disabled={busy}>Cancel</button>
        <button className="btn primary" disabled={!ready}>{busy ? 'Working…' : action}</button>
      </div>
    </form>
  </Dialog>;
}

export function ContinueDialog({ source, busy, error, onSubmit, onClose }: {
  source: { run_id: string; description: string; creator: string };
  busy: boolean; error: string; onSubmit: (creator: string, description: string) => void; onClose: () => void;
}) {
  const [creator, setCreator] = useState('');
  const [description, setDescription] = useState('');
  // Same default as the backend: the original description plus "cont".
  const fallback = [...slugDescription(source.description).split('-').slice(0, 5), 'cont'].join(' ');
  return <Dialog title="Continue as a new run" onClose={onClose} busy={busy}
    description={<>Copies the files, conversation and agent memory of <code>{source.run_id}</code> into a new run of your own. The original is never changed.</>}>
    <form onSubmit={event => { event.preventDefault(); if (creator.trim() && !busy) onSubmit(creator.trim(), description.trim()); }}>
      <NameField value={creator} onChange={setCreator} />
      <label className="field"><span>Short description <span className="optional">optional</span></span>
        <input value={description} onChange={event => setDescription(event.target.value)} placeholder={fallback} maxLength={200} autoComplete="off" />
      </label>
      <div className="preview" aria-label="Folder name">runs/{previewRunName(creator, description || fallback)}/</div>
      <DialogError error={error} />
      <div className="modal-actions">
        <button type="button" className="btn ghost" onClick={onClose} disabled={busy}>Cancel</button>
        <button className="btn primary" disabled={!creator.trim() || busy}><Icon name="continue" />{busy ? 'Copying…' : 'Continue'}</button>
      </div>
    </form>
  </Dialog>;
}

export function PushDialog({ runId, owner, branch, busy, error, onSubmit, onClose }: {
  runId: string; owner?: string; branch: string | null;
  busy: boolean; error: string; onSubmit: (creator: string, note: string) => void; onClose: () => void;
}) {
  const [creator, setCreator] = useState('');
  const [note, setNote] = useState('');
  return <Dialog title="Push run to GitHub" onClose={onClose} busy={busy}
    description={<>Commits only <code>runs/{runId}/</code> and pushes it{branch ? <> to <code className="branch-name">{branch}</code></> : ''}. Teammates get it with <code>git pull</code>.</>}>
    <form onSubmit={event => { event.preventDefault(); if (creator.trim() && !busy) onSubmit(creator.trim(), note); }}>
      <NameField value={creator} onChange={setCreator} />
      {owner && <p className="field-hint owner-hint">Only the run's creator ({owner}) can push it.</p>}
      <label className="field"><span>Commit note <span className="optional">optional</span></span>
        <input value={note} onChange={event => setNote(event.target.value.replace(/[\r\n]+/g, ' '))} placeholder="e.g. UART verified in QEMU" maxLength={120} autoComplete="off" />
      </label>
      <div className="preview" aria-label="Commit message"><span className="preview-label">commit</span>{previewCommitMessage(runId, note)}</div>
      {!branch && <p className="dialog-error">Git is not on a branch, so the push will be refused. Switch to a branch first.</p>}
      <DialogError error={error} />
      <div className="modal-actions">
        <button type="button" className="btn ghost" onClick={onClose} disabled={busy}>Cancel</button>
        <button className="btn primary" disabled={!creator.trim() || busy}><Icon name="up" />{busy ? 'Pushing…' : 'Commit & push'}</button>
      </div>
    </form>
  </Dialog>;
}

export function DeleteDialog({ title, runName, busy, error, onConfirm, onClose }: {
  title: string; runName?: string | null; busy: boolean; error: string; onConfirm: () => void; onClose: () => void;
}) {
  return <Dialog title={`Delete “${title}”?`} onClose={onClose} busy={busy}
    description={runName
      ? <>This deletes the conversation and the folder <code>runs/{runName}/</code> (files, builds, logs) on this computer. If it was already pushed, git will show the deletion.</>
      : <>This deletes the conversation. Its files in the old shared workspace are kept.</>}>
    <DialogError error={error} />
    <div className="modal-actions">
      <button type="button" className="btn ghost" onClick={onClose} disabled={busy} autoFocus>Cancel</button>
      <button type="button" className="btn danger" onClick={onConfirm} disabled={busy}><Icon name="trash" />{busy ? 'Deleting…' : 'Delete run'}</button>
    </div>
  </Dialog>;
}
