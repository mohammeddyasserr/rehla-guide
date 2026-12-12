import { useEffect, useMemo, useState } from 'react'
import { apiRequest, getErrorMessage } from './api.js'
import IngestionPanel from './IngestionPanel.jsx'
import { RehlaLogo, SearchIcon } from './EgyptianArt.jsx'

const WEEKDAYS = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']

const PRICE_STATUSES = [
  'known', 'foreigner_only', 'free', 'free_unconfirmed', 'unavailable', 'conflicting', 'unknown',
]
const HOURS_STATUSES = [
  'parsed', 'derived', 'verified', 'conditional', 'trip_based', 'conflicting', 'unknown',
]

const PRICE_PRESETS = [
  'egyptian_adult', 'egyptian_child', 'egyptian_student',
  'foreigner_adult', 'foreigner_child', 'foreigner_student',
]

function emptyHours() {
  return Object.fromEntries(
    WEEKDAYS.map((day) => [day, { enabled: false, open: '09:00', close: '17:00' }])
  )
}

const emptyForm = {
  externalId: '', name: '', nameAr: '', description: '', descriptionAr: '', address: '',
  city: '', categoryMain: '', categorySubs: '', latitude: '', longitude: '', averageVisit: '',
  isActive: true, priceStatus: 'unknown', hoursStatus: 'unknown',
  prices: [], hours: emptyHours(), documents: [],
}

function placeToForm(place) {
  const prices = Object.entries(place.ticket_price || {}).map(([key, value]) => ({
    key,
    amount: value?.amount ?? '',
    currency: value?.currency ?? 'EGP',
  }))

  const hours = emptyHours()
  for (const day of WEEKDAYS) {
    const value = place.opening_hours?.[day]
    if (value && typeof value === 'object') {
      hours[day] = { enabled: true, open: value.open || '09:00', close: value.close || '17:00' }
    }
  }

  return {
    externalId: place.external_id || '',
    name: place.name || '',
    nameAr: place.name_ar || '',
    description: place.description || '',
    descriptionAr: place.description_ar || '',
    address: place.address || '',
    city: place.city || '',
    categoryMain: place.category?.main || '',
    categorySubs: (place.category?.subcategories || []).join(', '),
    latitude: place.latitude ?? '',
    longitude: place.longitude ?? '',
    averageVisit: place.average_visit ?? '',
    isActive: Boolean(place.is_active),
    priceStatus: place.price_status || 'unknown',
    hoursStatus: place.hours_status || 'unknown',
    prices,
    hours,
    documents: place.documents || [],
  }
}

function optionalNumber(value, label) {
  if (value === '' || value === null || value === undefined) return null
  const number = Number(value)
  if (Number.isNaN(number)) throw new Error(`${label} must be a number.`)
  return number
}

function buildPayload(form) {
  if (!form.name.trim()) throw new Error('Place name is required.')
  if (!form.city.trim()) throw new Error('City is required.')
  if (!form.categoryMain.trim()) throw new Error('Main category is required.')

  const ticketPrice = {}
  for (const row of form.prices) {
    const key = row.key.trim()
    if (!key) throw new Error('Every price row needs a visitor category key.')
    if (ticketPrice[key]) throw new Error(`Duplicate price category: ${key}`)
    const amount = Number(row.amount)
    if (Number.isNaN(amount) || amount < 0) throw new Error(`Price for ${key} must be zero or more.`)
    const currency = String(row.currency || '').trim().toUpperCase()
    if (!/^[A-Z]{3}$/.test(currency)) throw new Error(`Currency for ${key} must be a 3-letter code.`)
    ticketPrice[key] = { amount, currency }
  }

  const openingHours = {}
  for (const day of WEEKDAYS) {
    const row = form.hours[day]
    if (!row?.enabled) continue
    if (!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(row.open) || !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(row.close)) {
      throw new Error(`Opening hours for ${day} must use HH:MM.`)
    }
    openingHours[day] = { open: row.open, close: row.close }
  }

  const payload = {
    name: form.name.trim(),
    name_ar: form.nameAr.trim() || null,
    description: form.description.trim() || null,
    description_ar: form.descriptionAr.trim() || null,
    city: form.city.trim(),
    address: form.address.trim() || null,
    category: {
      main: form.categoryMain.trim(),
      subcategories: form.categorySubs.split(',').map((item) => item.trim()).filter(Boolean),
    },
    latitude: optionalNumber(form.latitude, 'Latitude'),
    longitude: optionalNumber(form.longitude, 'Longitude'),
    average_visit: form.averageVisit === '' ? null : optionalNumber(form.averageVisit, 'Average visit'),
    is_active: form.isActive,
    ticket_price: ticketPrice,
    opening_hours: openingHours,
    price_status: form.priceStatus,
    hours_status: form.hoursStatus,
  }
  if (form.externalId.trim()) payload.external_id = form.externalId.trim()
  return payload
}

export default function AdminWorkspace({ session, onSignOut }) {
  const [places, setPlaces] = useState([])
  const [loadingPlaces, setLoadingPlaces] = useState(true)
  const [selectedPlace, setSelectedPlace] = useState(null)
  const [form, setForm] = useState(emptyForm)
  const [creatingPlace, setCreatingPlace] = useState(false)
  const [loadingPlace, setLoadingPlace] = useState(false)
  const [savingPlace, setSavingPlace] = useState(false)
  const [deletingPlace, setDeletingPlace] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [deletingDocument, setDeletingDocument] = useState(null)
  const [placeError, setPlaceError] = useState('')
  const [placeNotice, setPlaceNotice] = useState('')
  const [adminDialogOpen, setAdminDialogOpen] = useState(false)
  const [adminError, setAdminError] = useState('')
  const [adminNotice, setAdminNotice] = useState('')
  const [creatingAdmin, setCreatingAdmin] = useState(false)
  const [search, setSearch] = useState('')

  async function loadPlaces() {
    setLoadingPlaces(true)
    try {
      setPlaces(await apiRequest('/admin/places', { token: session.access_token }))
    } catch (error) {
      setPlaceError(getErrorMessage(error))
    } finally {
      setLoadingPlaces(false)
    }
  }

  useEffect(() => {
    loadPlaces()
  }, [session.access_token])

  const visiblePlaces = useMemo(() => {
    const needle = search.trim().toLowerCase()
    if (!needle) return places
    return places.filter((place) =>
      `${place.name} ${place.city}`.toLowerCase().includes(needle)
    )
  }, [places, search])

  async function openPlace(placeSummary) {
    setCreatingPlace(false)
    setSelectedPlace(placeSummary)
    setPlaceError('')
    setPlaceNotice('')
    setLoadingPlace(true)
    try {
      const details = await apiRequest(`/admin/places/${placeSummary.id}`, { token: session.access_token })
      setSelectedPlace(details)
      setForm(placeToForm(details))
    } catch (error) {
      setPlaceError(getErrorMessage(error))
    } finally {
      setLoadingPlace(false)
    }
  }

  function startCreatePlace() {
    setCreatingPlace(true)
    setSelectedPlace({ id: null, name: '' })
    setForm({ ...emptyForm, hours: emptyHours() })
    setPlaceError('')
    setPlaceNotice('')
  }

  function closePlace() {
    setSelectedPlace(null)
    setCreatingPlace(false)
    setPlaceError('')
    setPlaceNotice('')
  }

  function updateField(event) {
    const { name, value, checked, type } = event.target
    setForm((current) => ({ ...current, [name]: type === 'checkbox' ? checked : value }))
  }

  function updatePrice(index, field, value) {
    setForm((current) => ({
      ...current,
      prices: current.prices.map((row, rowIndex) =>
        rowIndex === index ? { ...row, [field]: value } : row
      ),
    }))
  }

  function addPriceRow() {
    setForm((current) => {
      const used = new Set(current.prices.map((row) => row.key))
      const nextKey = PRICE_PRESETS.find((key) => !used.has(key)) || 'other_adult'
      return {
        ...current,
        prices: [...current.prices, { key: nextKey, amount: '', currency: 'EGP' }],
      }
    })
  }

  function removePriceRow(index) {
    setForm((current) => ({
      ...current,
      prices: current.prices.filter((_, rowIndex) => rowIndex !== index),
    }))
  }

  function updateHours(day, field, value) {
    setForm((current) => ({
      ...current,
      hours: {
        ...current.hours,
        [day]: { ...current.hours[day], [field]: value },
      },
    }))
  }

  async function savePlace(event) {
    event.preventDefault()
    setPlaceError('')
    setPlaceNotice('')

    let payload
    try {
      payload = buildPayload(form)
    } catch (error) {
      setPlaceError(getErrorMessage(error))
      return
    }

    setSavingPlace(true)
    try {
      if (creatingPlace || !selectedPlace?.id) {
        const created = await apiRequest('/admin/places', {
          method: 'POST',
          token: session.access_token,
          body: payload,
        })
        const details = await apiRequest(`/admin/places/${created.id}`, { token: session.access_token })
        setCreatingPlace(false)
        setSelectedPlace(details)
        setForm(placeToForm(details))
        setPlaceNotice('Place created.')
        await loadPlaces()
      } else {
        const updated = await apiRequest(`/admin/places/${selectedPlace.id}`, {
          method: 'PATCH',
          token: session.access_token,
          body: payload,
        })
        setSelectedPlace(updated)
        setForm(placeToForm(updated))
        setPlaceNotice('Place information updated.')
        await loadPlaces()
      }
    } catch (error) {
      setPlaceError(getErrorMessage(error))
    } finally {
      setSavingPlace(false)
    }
  }

  async function deleteDocument(filename) {
    if (!window.confirm(`Delete “${filename}” from this place?`)) return
    if (uploading || deletingDocument) return
    setDeletingDocument(filename)
    setPlaceError('')
    setPlaceNotice('')
    try {
      await apiRequest(`/admin/places/${selectedPlace.id}/documents/${encodeURIComponent(filename)}`, {
        method: 'DELETE', token: session.access_token,
      })
      const updated = await apiRequest(`/admin/places/${selectedPlace.id}`, { token: session.access_token })
      setSelectedPlace(updated)
      setForm(placeToForm(updated))
      setPlaceNotice('PDF removed.')
    } catch (error) {
      setPlaceError(getErrorMessage(error))
    } finally {
      setDeletingDocument(null)
    }
  }

  async function createAdmin(event) {
    event.preventDefault()
    setAdminError('')
    setAdminNotice('')
    const adminForm = event.currentTarget
    const formData = new FormData(adminForm)
    setCreatingAdmin(true)
    try {
      const result = await apiRequest('/auth/admin/users', {
        method: 'POST',
        token: session.access_token,
        body: {
          name: formData.get('name'),
          email: formData.get('email'),
          password: formData.get('password'),
        },
      })
      setAdminNotice(`Admin account created for ${result.user.email}.`)
      setAdminDialogOpen(false)
      adminForm.reset()
    } catch (error) {
      setAdminError(getErrorMessage(error))
    } finally {
      setCreatingAdmin(false)
    }
  }

  async function deletePlace() {
    if (deletingPlace || savingPlace || uploading || deletingDocument) return
    if (!window.confirm(`Delete “${form.name || selectedPlace.name}” permanently?`)) return

    setDeletingPlace(true)
    setPlaceError('')
    setPlaceNotice('')
    try {
      await apiRequest(`/admin/places/${selectedPlace.id}`, {
        method: 'DELETE',
        token: session.access_token,
      })
      await loadPlaces()
      closePlace()
    } catch (error) {
      setPlaceError(getErrorMessage(error))
    } finally {
      setDeletingPlace(false)
    }
  }

  return (
    <main className="admin-shell">
      <header className="admin-topbar">
        <a className="brand-home" href="/" aria-label="Rehla Guide home">
          <RehlaLogo light compact tagline />
        </a>
        <div className="admin-topbar-actions">
          <span className="role-label">Content studio</span>
          <span className="admin-identity">{session.user.name || session.user.email}</span>
          <button className="quiet-button" type="button" onClick={onSignOut}>Sign out</button>
        </div>
      </header>

      <section className="admin-content">
        <div className="admin-heading-row">
          <div>
            <p className="eyebrow">REHLA GUIDE / CONTENT</p>
            <h1>Places</h1>
            <p className="admin-subtitle">Manage destination details and their knowledge documents.</p>
          </div>
          <div className="admin-heading-actions">
            <button className="primary-button" type="button" onClick={startCreatePlace}>
              New place
            </button>
            <button className="secondary-button" type="button" onClick={() => {
              setAdminDialogOpen(true)
              setAdminError('')
              setAdminNotice('')
            }}>Add an admin</button>
          </div>
        </div>

        {adminNotice && <p className="notice" role="status">{adminNotice}</p>}
        {placeError && !selectedPlace && <p className="error-message" role="alert">{placeError}</p>}

        <IngestionPanel
          token={session.access_token}
          onNotice={(message) => {
            setAdminNotice(message)
            setAdminError('')
          }}
        />

        <div className="admin-panel">
          <div className="admin-search">
            <label htmlFor="place-search">Search places</label>
            <div className="search-input">
              <SearchIcon />
              <input
                id="place-search"
                type="search"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="Name or city"
              />
            </div>
          </div>
          <div className="place-list-heading"><span>Place</span><span>City</span><span aria-hidden="true" /></div>
          <div className="place-list" aria-live="polite">
            {loadingPlaces && <p className="muted-copy">Loading places...</p>}
            {!loadingPlaces && visiblePlaces.length === 0 && !placeError && (
              <p className="empty-admin">{places.length ? 'No places match your search.' : 'No places have been added yet.'}</p>
            )}
            {visiblePlaces.map((place) => (
              <button className="place-row" type="button" key={place.id} onClick={() => openPlace(place)}>
                <span className="place-name">{place.name}</span>
                <span className="place-city">{place.city}</span>
                <span className="row-arrow" aria-hidden="true">↗</span>
              </button>
            ))}
          </div>
        </div>
      </section>

      {selectedPlace && (
        <div className="modal-backdrop" role="presentation" onMouseDown={(event) => {
          if (event.target === event.currentTarget) closePlace()
        }}>
          <section className="place-modal" role="dialog" aria-modal="true" aria-labelledby="place-modal-title">
            <header className="modal-header">
              <div>
                <p className="eyebrow">{creatingPlace ? 'NEW PLACE' : 'PLACE DETAILS'}</p>
                <h2 id="place-modal-title">
                  {loadingPlace ? 'Loading place...' : form.name || selectedPlace.name}
                </h2>
              </div>
              <button className="icon-close" type="button" onClick={closePlace} aria-label="Close place details">×</button>
            </header>
            {loadingPlace ? <p className="center-status">Loading place information...</p> : (
              <form className="place-form" onSubmit={savePlace} noValidate>
                {placeError && <p className="error-message" role="alert">{placeError}</p>}
                {placeNotice && <p className="notice" role="status">{placeNotice}</p>}
                <section className="form-section" aria-labelledby="identity-title">
                  <h3 id="identity-title">Identity</h3>
                  <div className="form-grid">
                    <label>External ID<input name="externalId" value={form.externalId} onChange={updateField} placeholder="Generated automatically if blank" maxLength={128} /></label>
                    <label>Place name<input name="name" value={form.name} onChange={updateField} required maxLength={200} /></label>
                    <label>Arabic name<input name="nameAr" value={form.nameAr} onChange={updateField} dir="rtl" maxLength={200} /></label>
                    <label>City<input name="city" value={form.city} onChange={updateField} required maxLength={100} /></label>
                    <label className="full-width">Description<textarea name="description" value={form.description} onChange={updateField} rows={3} /></label>
                    <label className="full-width">Arabic description<textarea name="descriptionAr" value={form.descriptionAr} onChange={updateField} rows={3} dir="rtl" /></label>
                    <label className="full-width">Address<input name="address" value={form.address} onChange={updateField} /></label>
                    <label>Main category<input name="categoryMain" value={form.categoryMain} onChange={updateField} required /></label>
                    <label>Subcategories<input name="categorySubs" value={form.categorySubs} onChange={updateField} placeholder="Museum, Historic site" /></label>
                    <label>Latitude<input name="latitude" type="number" step="any" value={form.latitude} onChange={updateField} /></label>
                    <label>Longitude<input name="longitude" type="number" step="any" value={form.longitude} onChange={updateField} /></label>
                    <label>Average visit (minutes)<input name="averageVisit" type="number" min="1" value={form.averageVisit} onChange={updateField} /></label>
                    <label className="active-toggle"><input name="isActive" type="checkbox" checked={form.isActive} onChange={updateField} /> Active place</label>
                  </div>
                </section>

                <section className="form-section" aria-labelledby="status-title">
                  <h3 id="status-title">Data confidence</h3>
                  <div className="form-grid">
                    <label>Price status
                      <select name="priceStatus" value={form.priceStatus} onChange={updateField}>
                        {PRICE_STATUSES.map((status) => <option key={status} value={status}>{status}</option>)}
                      </select>
                    </label>
                    <label>Hours status
                      <select name="hoursStatus" value={form.hoursStatus} onChange={updateField}>
                        {HOURS_STATUSES.map((status) => <option key={status} value={status}>{status}</option>)}
                      </select>
                    </label>
                  </div>
                </section>

                <section className="form-section" aria-labelledby="prices-title">
                  <div className="form-section-heading">
                    <h3 id="prices-title">Ticket prices</h3>
                    <button className="secondary-button small" type="button" onClick={addPriceRow}>Add price</button>
                  </div>
                  {form.prices.length === 0 && <p className="muted-copy">No ticket price recorded. Unknown prices stay unknown.</p>}
                  {form.prices.map((row, index) => (
                    <div className="repeater-row" key={`price-${index}`}>
                      <label>Visitor category
                        <input
                          value={row.key}
                          onChange={(event) => updatePrice(index, 'key', event.target.value)}
                          placeholder="egyptian_adult"
                          list="price-presets"
                        />
                      </label>
                      <label>Amount
                        <input type="number" min="0" step="0.01" value={row.amount} onChange={(event) => updatePrice(index, 'amount', event.target.value)} />
                      </label>
                      <label>Currency
                        <input value={row.currency} onChange={(event) => updatePrice(index, 'currency', event.target.value)} maxLength={3} />
                      </label>
                      <button className="remove-button" type="button" onClick={() => removePriceRow(index)}>Remove</button>
                    </div>
                  ))}
                  <datalist id="price-presets">
                    {PRICE_PRESETS.map((preset) => <option key={preset} value={preset} />)}
                  </datalist>
                </section>

                <section className="form-section" aria-labelledby="hours-title">
                  <h3 id="hours-title">Opening hours</h3>
                  <p className="muted-copy">Leave a day unchecked when the hours are unknown or not recorded. Unknown is not the same as closed.</p>
                  <div className="hours-grid">
                    {WEEKDAYS.map((day) => (
                      <div className="hours-row" key={day}>
                        <label className="hours-toggle">
                          <input
                            type="checkbox"
                            checked={form.hours[day].enabled}
                            onChange={(event) => updateHours(day, 'enabled', event.target.checked)}
                          />
                          {day}
                        </label>
                        <input
                          type="time"
                          value={form.hours[day].open}
                          onChange={(event) => updateHours(day, 'open', event.target.value)}
                          disabled={!form.hours[day].enabled}
                          aria-label={`${day} opening time`}
                        />
                        <input
                          type="time"
                          value={form.hours[day].close}
                          onChange={(event) => updateHours(day, 'close', event.target.value)}
                          disabled={!form.hours[day].enabled}
                          aria-label={`${day} closing time`}
                        />
                      </div>
                    ))}
                  </div>
                </section>

                <div className="form-actions">
                  {!creatingPlace && (
                    <button
                      className="danger-button"
                      type="button"
                      onClick={deletePlace}
                      disabled={deletingPlace || savingPlace || uploading || Boolean(deletingDocument)}
                    >
                      {deletingPlace ? 'Deleting place...' : 'Delete place'}
                    </button>
                  )}
                  <button
                    className="primary-button"
                    type="submit"
                    disabled={savingPlace || deletingPlace || uploading || Boolean(deletingDocument)}
                  >
                    {savingPlace ? 'Saving...' : creatingPlace ? 'Create place' : 'Update place'}
                  </button>
                </div>

                <section className="documents-section" aria-labelledby="documents-title">
                  <div className="documents-heading">
                    <div><p className="eyebrow">KNOWLEDGE BASE</p><h3 id="documents-title">PDF documents</h3></div>
                    <span className="document-count">{form.documents.length}</span>
                  </div>
                  {creatingPlace ? (
                    <p className="muted-copy">Create the place first, then upload PDF documents.</p>
                  ) : (
                    <>
                      {form.documents.length ? (
                        <ul className="document-list" aria-busy={Boolean(deletingDocument)}>
                          {form.documents.map((filename) => {
                            const displayName = filename.split('/').pop()
                            const isDeleting = deletingDocument === displayName
                            return (
                              <li key={filename}>
                                <span className="pdf-mark" aria-hidden="true">PDF</span>
                                <span className="document-name">{displayName}</span>
                                {isDeleting && <span className="document-status" role="status">Deleting...</span>}
                                <button
                                  className="remove-button"
                                  type="button"
                                  onClick={() => deleteDocument(displayName)}
                                  aria-label={`Delete ${filename}`}
                                  disabled={Boolean(deletingDocument) || uploading}
                                >
                                  {isDeleting ? 'Deleting...' : 'Delete'}
                                </button>
                              </li>
                            )
                          })}
                        </ul>
                      ) : <p className="muted-copy no-documents">No PDF documents for this place.</p>}
                      <div className="upload-row" aria-busy={uploading}>
                        <label className={`file-picker${uploading || deletingDocument ? ' is-disabled' : ''}`}>
                          {uploading ? 'Uploading...' : 'Upload PDF files'}
                          <input
                            name="files"
                            type="file"
                            accept="application/pdf,.pdf"
                            multiple
                            disabled={uploading || Boolean(deletingDocument)}
                            onChange={async (event) => {
                              const files = event.currentTarget.files
                              if (!files?.length) return

                              const selectedFiles = Array.from(files)
                              const invalidFile = selectedFiles.find(
                                (file) => !file.name.toLowerCase().endsWith('.pdf')
                              )
                              if (invalidFile) {
                                setPlaceError(`Only PDF files are allowed: ${invalidFile.name}`)
                                event.currentTarget.value = ''
                                return
                              }

                              const body = new FormData()
                              for (const file of selectedFiles) body.append('files', file)

                              setUploading(true)
                              setPlaceError('')
                              setPlaceNotice('')
                              try {
                                const uploadResult = await apiRequest(
                                  `/admin/places/${selectedPlace.id}/documents`,
                                  { method: 'POST', token: session.access_token, body }
                                )

                                setForm((current) => ({
                                  ...current,
                                  documents: uploadResult.documents || current.documents,
                                }))
                                setPlaceNotice('PDF files uploaded and indexed.')

                                try {
                                  const updated = await apiRequest(
                                    `/admin/places/${selectedPlace.id}`,
                                    { token: session.access_token }
                                  )
                                  setSelectedPlace(updated)
                                  setForm(placeToForm(updated))
                                } catch {
                                  setSelectedPlace((current) => ({
                                    ...current,
                                    documents: uploadResult.documents || current.documents,
                                  }))
                                }
                              } catch (error) {
                                setPlaceError(getErrorMessage(error))
                              } finally {
                                setUploading(false)
                                event.currentTarget.value = ''
                              }
                            }}
                          />
                        </label>
                        {uploading && <span className="document-status" role="status">Uploading and indexing PDFs...</span>}
                      </div>
                    </>
                  )}
                </section>
              </form>
            )}
          </section>
        </div>
      )}

      {adminDialogOpen && (
        <div className="modal-backdrop" role="presentation" onMouseDown={(event) => {
          if (event.target === event.currentTarget) setAdminDialogOpen(false)
        }}>
          <section className="admin-modal" role="dialog" aria-modal="true" aria-labelledby="admin-modal-title">
            <header className="modal-header">
              <div><p className="eyebrow">ACCESS MANAGEMENT</p><h2 id="admin-modal-title">Add an admin</h2></div>
              <button className="icon-close" type="button" onClick={() => setAdminDialogOpen(false)} aria-label="Close add admin dialog">×</button>
            </header>
            {adminError && <p className="error-message" role="alert">{adminError}</p>}
            <form className="auth-form admin-create-form" onSubmit={createAdmin}>
              <label>Name<input name="name" autoComplete="name" required maxLength={100} /></label>
              <label>Email<input name="email" type="email" autoComplete="email" required /></label>
              <label>Password<input name="password" type="password" autoComplete="new-password" minLength={8} required /></label>
              <button className="primary-button" type="submit" disabled={creatingAdmin}>{creatingAdmin ? 'Creating...' : 'Create admin account'}</button>
            </form>
          </section>
        </div>
      )}
    </main>
  )
}
