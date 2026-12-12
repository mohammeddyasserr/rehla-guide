import { useEffect, useMemo, useState } from 'react'
import { apiRequest, getErrorMessage } from './api.js'

function formatDate(value) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(date)
}

function statusTone(status) {
  if (['in_sync', 'applied'].includes(status)) return 'success'
  if (['failed', 'rejected', 'partial'].includes(status)) return 'warning'
  if (status === 'pending_review') return 'warning'
  return 'neutral'
}

function emptyDecisions(detail) {
  const next = {}
  for (const item of detail?.items || []) {
    const resolutions = {}
    for (const conflict of item.conflicts || []) {
      resolutions[conflict.field] = 'existing'
    }
    next[item.external_id] = { resolutions }
  }
  return next
}

export default function IngestionPanel({ token, onNotice }) {
  const [batches, setBatches] = useState([])
  const [selected, setSelected] = useState(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [file, setFile] = useState(null)
  const [decisions, setDecisions] = useState({})
  const [acceptDuplicates, setAcceptDuplicates] = useState({})

  const pendingConflicts = useMemo(
    () => (selected?.items || []).filter((item) => item.status === 'pending' && (item.conflicts || []).length > 0),
    [selected]
  )

  async function loadBatches(selectId = null) {
    try {
      const rows = await apiRequest('/admin/ingestion/batches?limit=25', { token })
      setBatches(rows)
      if (selectId) {
        const detail = await apiRequest(`/admin/ingestion/batches/${selectId}`, { token })
        setSelected(detail)
        setDecisions(emptyDecisions(detail))
      }
    } catch (requestError) {
      setError(getErrorMessage(requestError))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    loadBatches()
  }, [token])

  function reportNotice(message) {
    setNotice(message)
    if (onNotice) onNotice(message)
  }

  async function openBatch(batchId) {
    setError('')
    setNotice('')
    setBusy('opening')
    try {
      const detail = await apiRequest(`/admin/ingestion/batches/${batchId}`, { token })
      setSelected(detail)
      setDecisions(emptyDecisions(detail))
      setAcceptDuplicates({})
    } catch (requestError) {
      setError(getErrorMessage(requestError))
    } finally {
      setBusy('')
    }
  }

  async function preview(event) {
    event.preventDefault()
    // React clears currentTarget after the handler yields; keep the form now.
    const form = event.currentTarget
    if (!file || busy) return
    setError('')
    setNotice('')
    setBusy('preview')
    try {
      const body = new FormData()
      body.append('file', file)
      const detail = await apiRequest('/admin/ingestion/preview', {
        method: 'POST',
        token,
        body,
      })
      setSelected(detail)
      setDecisions(emptyDecisions(detail))
      setAcceptDuplicates({})
      setFile(null)
      form.reset()
      if (detail.status === 'failed') {
        const firstError = detail.report?.errors?.[0]?.error || 'The file could not be read.'
        setError(`Upload rejected: ${firstError}`)
      } else {
        reportNotice(
          detail.idempotent_replay
            ? 'This dataset was already previewed; the existing history entry is shown.'
            : `Preview ready: ${detail.counts?.total ?? 0} records, ${detail.counts?.conflicts ?? 0} conflicts.`
        )
      }
      await loadBatches()
    } catch (requestError) {
      setError(getErrorMessage(requestError))
    } finally {
      setBusy('')
    }
  }

  async function approve() {
    if (!selected || busy) return
    setError('')
    setNotice('')
    setBusy('approve')
    try {
      const payload = { decisions: {} }
      for (const [externalId, decision] of Object.entries(decisions)) {
        payload.decisions[externalId] = { resolutions: decision.resolutions }
        if (acceptDuplicates[externalId]) payload.decisions[externalId].accept_duplicate = true
      }
      const detail = await apiRequest(`/admin/ingestion/batches/${selected.batch_id}/approve`, {
        method: 'POST',
        token,
        body: payload,
      })
      setSelected(detail)
      setDecisions(emptyDecisions(detail))
      reportNotice(
        detail.sync_status === 'in_sync'
          ? 'Batch approved and synchronized to PostgreSQL and the search index used by the agent.'
          : 'Batch approved in PostgreSQL, but search-index synchronization failed. Use Retry synchronization.'
      )
      await loadBatches()
    } catch (requestError) {
      setError(getErrorMessage(requestError))
    } finally {
      setBusy('')
    }
  }

  async function retrySync() {
    if (!selected || busy) return
    setError('')
    setNotice('')
    setBusy('retry')
    try {
      const detail = await apiRequest(`/admin/ingestion/batches/${selected.batch_id}/retry-sync`, {
        method: 'POST',
        token,
      })
      setSelected(detail)
      reportNotice(
        detail.sync_status === 'in_sync'
          ? 'Synchronization retried successfully.'
          : 'Synchronization still failing; the error is shown below.'
      )
      await loadBatches()
    } catch (requestError) {
      setError(getErrorMessage(requestError))
    } finally {
      setBusy('')
    }
  }

  async function reject() {
    if (!selected || busy || !window.confirm('Reject this batch? No places will be written.')) return
    setError('')
    setNotice('')
    setBusy('reject')
    try {
      const detail = await apiRequest(`/admin/ingestion/batches/${selected.batch_id}/reject`, {
        method: 'POST',
        token,
      })
      setSelected(detail)
      reportNotice('Batch rejected; no places were written.')
      await loadBatches()
    } catch (requestError) {
      setError(getErrorMessage(requestError))
    } finally {
      setBusy('')
    }
  }

  function updateResolution(externalId, field, value) {
    const paired = {
      ticket_price: 'price_status',
      price_status: 'ticket_price',
      opening_hours: 'hours_status',
      hours_status: 'opening_hours',
    }
    setDecisions((current) => {
      const currentItem = current[externalId] || {}
      const resolutions = { ...(currentItem.resolutions || {}), [field]: value }
      const pair = paired[field]
      if (pair && pair in resolutions) resolutions[pair] = value
      return {
        ...current,
        [externalId]: {
          ...currentItem,
          resolutions,
        },
      }
    })
  }

  return (
    <section className="ingestion-panel" aria-labelledby="ingestion-title">
      <div className="ingestion-heading">
        <div>
          <p className="eyebrow">CONTINUOUS DATA INGESTION</p>
          <h2 id="ingestion-title">Dataset uploads</h2>
          <p className="admin-subtitle">
            Upload JSON, CSV, XLSX, or XLSM. Preview first; approval is the only step that writes places.
          </p>
        </div>
        <span className="ingestion-mark" aria-hidden="true">⇪</span>
      </div>

      <form className="ingestion-upload" onSubmit={preview}>
        <label className="file-picker">
          {busy === 'preview' ? 'Reading and validating...' : file ? file.name : 'Choose a dataset file'}
          <input
            type="file"
            accept=".json,.csv,.xlsx,.xlsm,application/json,text/csv"
            onChange={(event) => setFile(event.currentTarget.files?.[0] || null)}
            disabled={Boolean(busy)}
          />
        </label>
        <button className="primary-button" type="submit" disabled={!file || Boolean(busy)}>
          {busy === 'preview' ? 'Previewing...' : 'Preview upload'}
        </button>
      </form>
      <p className="composer-hint">
        Preview never changes places or Chroma. Conflicts default to keeping existing data, including manually verified values.
      </p>

      {error && <p className="error-message" role="alert">{error}</p>}
      {notice && <p className="notice" role="status">{notice}</p>}

      <div className="ingestion-grid">
        <div className="ingestion-history">
          <div className="ingestion-subheading">
            <h3>History</h3>
            <span className="document-count">{batches.length}</span>
          </div>
          {loading && <p className="muted-copy">Loading ingestion history...</p>}
          {!loading && batches.length === 0 && <p className="muted-copy">No datasets have been uploaded yet.</p>}
          <ul>
            {batches.map((batch) => (
              <li key={batch.batch_id}>
                <button
                  type="button"
                  className={`ingestion-row${selected?.batch_id === batch.batch_id ? ' is-active' : ''}`}
                  onClick={() => openBatch(batch.batch_id)}
                >
                  <span className="ingestion-row-main">
                    <strong>{batch.source_name}</strong>
                    <span className="muted-inline">{formatDate(batch.created_at)} · {batch.source_format.toUpperCase()}</span>
                  </span>
                  <span className={`status-badge ${statusTone(batch.status)}`}>{batch.status}</span>
                  <span className={`status-badge ${statusTone(batch.sync_status)}`}>{batch.sync_status}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>

        <div className="ingestion-detail">
          {!selected && <p className="muted-copy">Select a history entry or upload a dataset to see its detailed report.</p>}
          {selected && (
            <>
              <div className="ingestion-subheading">
                <h3>{selected.source_name}</h3>
                <span className={`status-badge ${statusTone(selected.status)}`}>{selected.status}</span>
              </div>
              <dl className="ingestion-stats">
                <div><dt>Records</dt><dd>{selected.counts?.total ?? selected.report?.summary?.places_normalized ?? 0}</dd></div>
                <div><dt>New</dt><dd>{selected.counts?.create ?? 0}</dd></div>
                <div><dt>Updates</dt><dd>{selected.counts?.update ?? 0}</dd></div>
                <div><dt>Conflicts</dt><dd>{selected.counts?.conflicts ?? 0}</dd></div>
                <div><dt>Duplicates</dt><dd>{selected.counts?.duplicate ?? 0}</dd></div>
                <div><dt>Unchanged</dt><dd>{selected.counts?.unchanged ?? 0}</dd></div>
              </dl>

              <div className="sync-line">
                <span className={`status-badge ${statusTone(selected.postgres_status)}`}>PostgreSQL: {selected.postgres_status}</span>
                <span className={`status-badge ${statusTone(selected.chroma_status)}`}>Chroma: {selected.chroma_status}</span>
                <span className={`status-badge ${statusTone(selected.sync_status)}`}>Sync: {selected.sync_status}</span>
              </div>
              {selected.sync_error && <p className="error-message" role="alert">{selected.sync_error}</p>}

              {selected.status === 'pending_review' && (
                <p className="inline-warning">
                  {pendingConflicts.length} record(s) need review. Every conflict defaults to “Keep existing”;
                  choose “Use uploaded” only after checking the source.
                </p>
              )}

              <div className="ingestion-actions">
                {['previewed', 'pending_review'].includes(selected.status) && (
                  <>
                    <button className="primary-button" type="button" onClick={approve} disabled={Boolean(busy)}>
                      {busy === 'approve' ? 'Approving...' : 'Approve and apply'}
                    </button>
                    <button className="danger-button" type="button" onClick={reject} disabled={Boolean(busy)}>
                      {busy === 'reject' ? 'Rejecting...' : 'Reject batch'}
                    </button>
                  </>
                )}
                {selected.status === 'applied' && selected.sync_status !== 'in_sync' && (
                  <button className="secondary-button" type="button" onClick={retrySync} disabled={Boolean(busy)}>
                    {busy === 'retry' ? 'Retrying...' : 'Retry synchronization'}
                  </button>
                )}
              </div>

              {(selected.report?.errors || []).length > 0 && (
                <div className="warning-card result-card">
                  <h4>Import errors</h4>
                  <ul>
                    {selected.report.errors.map((entry, index) => (
                      <li key={index}>{entry.external_id ? `${entry.external_id}: ` : ''}{entry.error}</li>
                    ))}
                  </ul>
                </div>
              )}

              {(selected.report?.warnings || []).length > 0 && (
                <details className="result-card citation-card">
                  <summary>Warnings ({selected.report.warnings.length})</summary>
                  <ul>{selected.report.warnings.map((warning, index) => <li key={index}>{warning}</li>)}</ul>
                </details>
              )}

              <div className="ingestion-items">
                {(selected.items || []).map((item) => (
                  <article className={`ingestion-item action-${item.action}`} key={item.id}>
                    <div className="ingestion-item-heading">
                      <div>
                        <strong>{item.name || item.external_id}</strong>
                        <span className="muted-inline"> · {item.external_id} · {item.city || 'city unknown'}</span>
                      </div>
                      <span className={`status-badge ${statusTone(item.status)}`}>{item.action} / {item.status}</span>
                    </div>

                    {item.existing_external_id && item.action === 'duplicate' && (
                      <p className="inline-warning">Possible duplicate of {item.existing_external_id}.</p>
                    )}

                    {(item.conflicts || []).length > 0 && item.status === 'pending' && (
                      <div className="conflict-list">
                        {item.conflicts.map((conflict) => (
                          <div className="conflict-row" key={`${item.id}-${conflict.field}`}>
                            <div>
                              <strong>{conflict.field}</strong>
                              {conflict.manual_verified && <span className="status-badge warning">manually verified</span>}
                              <p className="muted-inline">
                                Existing: {JSON.stringify(conflict.existing)} · Uploaded: {JSON.stringify(conflict.incoming)}
                              </p>
                            </div>
                            <select
                              value={decisions[item.external_id]?.resolutions?.[conflict.field] || 'existing'}
                              onChange={(event) => updateResolution(item.external_id, conflict.field, event.target.value)}
                              aria-label={`Resolution for ${item.external_id} ${conflict.field}`}
                            >
                              <option value="existing">Keep existing</option>
                              <option value="incoming">Use uploaded</option>
                            </select>
                          </div>
                        ))}
                      </div>
                    )}

                    {item.action === 'duplicate' && item.status === 'pending' && (
                      <label className="accept-duplicate">
                        <input
                          type="checkbox"
                          checked={Boolean(acceptDuplicates[item.external_id])}
                          onChange={(event) => setAcceptDuplicates((current) => ({
                            ...current,
                            [item.external_id]: event.target.checked,
                          }))}
                        />
                        This is not a duplicate; create it as a new place
                      </label>
                    )}

                    {(item.warnings || []).length > 0 && (
                      <ul className="stop-warnings">
                        {item.warnings.map((warning, index) => <li key={index}>{warning}</li>)}
                      </ul>
                    )}
                    {item.error && <p className="error-message" role="alert">{item.error}</p>}
                  </article>
                ))}
              </div>
            </>
          )}
        </div>
      </div>
    </section>
  )
}
