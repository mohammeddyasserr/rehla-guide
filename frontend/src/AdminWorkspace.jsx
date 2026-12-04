import { useEffect, useState } from 'react'
import { apiRequest, getErrorMessage } from './api.js'

const ticketTypes = [
  { key: 'egyptian_adult', label: 'Egyptian adult' },
  { key: 'egyptian_child', label: 'Egyptian child' },
  { key: 'foreigner_adult', label: 'Foreigner adult' },
  { key: 'foreigner_child', label: 'Foreigner child' },
]
const weekdays = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday']

function ticketPriceForForm(value = {}) {
  const result = { ...value }
  for (const { key } of ticketTypes) {
    result[key] = {
      ...value[key],
      amount: value[key]?.amount ?? '',
      currency: value[key]?.currency ?? 'EGP',
    }
  }
  return result
}

function openingHoursForForm(value = {}) {
  const result = { ...value }
  for (const day of weekdays) {
    result[day] = {
      ...value[day],
      open: value[day]?.open ?? '',
      close: value[day]?.close ?? '',
    }
  }
  return result
}

const emptyPlace = {
  name: '', city: '', description: '', address: '', categoryMain: '', categorySubs: '',
  latitude: '', longitude: '', averageVisit: '', isActive: true,
  ticketPrice: ticketPriceForForm(), openingHours: openingHoursForForm(), documents: [],
}

function placeToForm(place) {
  return {
    name: place.name || '',
    city: place.city || '',
    description: place.description || '',
    address: place.address || '',
    categoryMain: place.category?.main || '',
    categorySubs: (place.category?.subcategories || []).join(', '),
    latitude: place.latitude ?? '',
    longitude: place.longitude ?? '',
    averageVisit: place.average_visit ?? '',
    isActive: place.is_active,
    ticketPrice: ticketPriceForForm(place.ticket_price || {}),
    openingHours: openingHoursForForm(place.opening_hours || {}),
    documents: place.documents || [],
  }
}

function optionalNumber(value) {
  return value === '' ? null : Number(value)
}

export default function AdminWorkspace({ session, onSignOut }) {
  const [places, setPlaces] = useState([])
  const [loadingPlaces, setLoadingPlaces] = useState(true)
  const [selectedPlace, setSelectedPlace] = useState(null)
  const [isCreatingPlace, setIsCreatingPlace] = useState(false)
  const [form, setForm] = useState(emptyPlace)
  const [loadingPlace, setLoadingPlace] = useState(false)
  const [savingPlace, setSavingPlace] = useState(false)
  const [deletingPlace, setDeletingPlace] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [pendingUploadFiles, setPendingUploadFiles] = useState([])
  const [deletingDocument, setDeletingDocument] = useState(null)
  const [placeError, setPlaceError] = useState('')
  const [placeNotice, setPlaceNotice] = useState('')
  const [adminDialogOpen, setAdminDialogOpen] = useState(false)
  const [adminError, setAdminError] = useState('')
  const [adminNotice, setAdminNotice] = useState('')
  const [creatingAdmin, setCreatingAdmin] = useState(false)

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

  async function openPlace(placeSummary) {
    setIsCreatingPlace(false)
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

  function closePlace() {
    setSelectedPlace(null)
    setIsCreatingPlace(false)
    setForm(emptyPlace)
    setPlaceError('')
    setPlaceNotice('')
  }

  function openNewPlace() {
    setSelectedPlace(null)
    setIsCreatingPlace(true)
    setForm(emptyPlace)
    setPendingUploadFiles([])
    setPlaceError('')
    setPlaceNotice('')
  }

  function updateField(event) {
    const { name, value, checked, type } = event.target
    setForm((current) => ({ ...current, [name]: type === 'checkbox' ? checked : value }))
  }

  function updateStructuredField(groupName, groupKey, fieldName, value) {
    setForm((current) => ({
      ...current,
      [groupName]: {
        ...current[groupName],
        [groupKey]: { ...current[groupName][groupKey], [fieldName]: value },
      },
    }))
  }

  async function savePlace(event) {
    event.preventDefault()
    setPlaceError('')
    setPlaceNotice('')
    const ticketPrice = { ...form.ticketPrice }
    for (const { key } of ticketTypes) {
      const ticket = form.ticketPrice[key]
      ticketPrice[key] = {
        ...ticket,
        amount: ticket.amount === '' ? null : Number(ticket.amount),
        currency: ticket.currency.trim() || 'EGP',
      }
    }
    const openingHours = { ...form.openingHours }
    for (const day of weekdays) openingHours[day] = { ...form.openingHours[day] }

    setSavingPlace(true)
    try {
      const savedPlace = await apiRequest(
        isCreatingPlace ? '/admin/places' : `/admin/places/${selectedPlace.id}`,
        {
        method: isCreatingPlace ? 'POST' : 'PATCH',
        token: session.access_token,
        body: {
          name: form.name,
          city: form.city,
          description: form.description || null,
          address: form.address || null,
          category: {
            main: form.categoryMain,
            subcategories: form.categorySubs.split(',').map((item) => item.trim()).filter(Boolean),
          },
          latitude: optionalNumber(form.latitude),
          longitude: optionalNumber(form.longitude),
          average_visit: optionalNumber(form.averageVisit),
          is_active: form.isActive,
          ticket_price: ticketPrice,
          opening_hours: openingHours,
        },
        },
      )
      if (isCreatingPlace) {
        setSelectedPlace(savedPlace)
        setIsCreatingPlace(false)
        setPlaceNotice(pendingUploadFiles.length
          ? 'Place created. Uploading and indexing the selected PDFs...'
          : 'Place created. You can upload its PDF documents below.')
        if (pendingUploadFiles.length) {
          const body = new FormData()
          for (const file of pendingUploadFiles) body.append('files', file)
          setUploading(true)
          setPendingUploadFiles([])
          try {
            const uploadResult = await apiRequest(`/admin/places/${savedPlace.id}/documents`, {
              method: 'POST', token: session.access_token, body,
            })
            setPlaceNotice('Place created and PDF files uploaded and indexed.')
            setForm((current) => ({
              ...current,
              documents: uploadResult.documents || current.documents,
            }))
          } catch (error) {
            setPlaceError(`Place created, but the PDF upload failed: ${getErrorMessage(error)}`)
          } finally {
            setUploading(false)
          }
        }
        try {
          const details = await apiRequest(`/admin/places/${savedPlace.id}`, { token: session.access_token })
          setSelectedPlace(details)
          setForm(placeToForm(details))
        } catch {
          setForm((current) => ({ ...current, documents: savedPlace.documents || [] }))
        }
      } else {
        setSelectedPlace(savedPlace)
        setForm(placeToForm(savedPlace))
        setPlaceNotice('Place information updated.')
      }
      await loadPlaces()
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
        <a className="wordmark" href="/" aria-label="Rehla Guide home">rehla<span>.</span></a>
        <div className="admin-topbar-actions">
          <span className="role-label">ADMIN</span>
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
            <button className="primary-button" type="button" onClick={openNewPlace}>Add place</button>
            <button className="secondary-button" type="button" onClick={() => {
              setAdminDialogOpen(true)
              setAdminError('')
              setAdminNotice('')
            }}>Add an admin</button>
          </div>
        </div>

        {adminNotice && <p className="notice" role="status">{adminNotice}</p>}
        {placeError && !selectedPlace && <p className="error-message" role="alert">{placeError}</p>}
        <div className="place-list-heading"><span>PLACE</span><span>CITY</span></div>
        <div className="place-list" aria-live="polite">
          {loadingPlaces && <p className="muted-copy">Loading places...</p>}
          {!loadingPlaces && places.length === 0 && !placeError && (
            <div className="empty-admin">
              <span>No places have been added yet.</span>
              <button className="primary-button" type="button" onClick={openNewPlace}>Add place</button>
            </div>
          )}
          {places.map((place) => (
            <button className="place-row" type="button" key={place.id} onClick={() => openPlace(place)}>
              <span className="place-name">{place.name}</span>
              <span className="place-city">{place.city}</span>
              <span className="row-arrow" aria-hidden="true">↗</span>
            </button>
          ))}
        </div>
      </section>

      {(selectedPlace || isCreatingPlace) && (
        <div className="modal-backdrop" role="presentation" onMouseDown={(event) => {
          if (event.target === event.currentTarget) closePlace()
        }}>
          <section className="place-modal" role="dialog" aria-modal="true" aria-labelledby="place-modal-title">
            <header className="modal-header">
              <div><p className="eyebrow">{isCreatingPlace ? 'NEW PLACE' : 'PLACE DETAILS'}</p><h2 id="place-modal-title">{loadingPlace ? 'Loading place...' : form.name || selectedPlace?.name || 'Add place'}</h2></div>
              <button className="icon-close" type="button" onClick={closePlace} aria-label="Close place details">×</button>
            </header>
            {loadingPlace ? <p className="center-status">Loading place information...</p> : (
              <form className="place-form" onSubmit={savePlace}>
                {placeError && <p className="error-message" role="alert">{placeError}</p>}
                {placeNotice && <p className="notice" role="status">{placeNotice}</p>}
                <div className="form-grid">
                  <label>Place name<input name="name" value={form.name} onChange={updateField} required maxLength={200} /></label>
                  <label>City<input name="city" value={form.city} onChange={updateField} required maxLength={100} /></label>
                  <label className="full-width">Description<textarea name="description" value={form.description} onChange={updateField} rows={3} /></label>
                  <label className="full-width">Address<input name="address" value={form.address} onChange={updateField} /></label>
                  <label>Category<input name="categoryMain" value={form.categoryMain} onChange={updateField} required /></label>
                  <label>Subcategories<input name="categorySubs" value={form.categorySubs} onChange={updateField} placeholder="Museum, Historic site" /></label>
                  <label>Latitude<input name="latitude" type="number" step="any" value={form.latitude} onChange={updateField} /></label>
                  <label>Longitude<input name="longitude" type="number" step="any" value={form.longitude} onChange={updateField} /></label>
                  <label>Average visit (minutes)<input name="averageVisit" type="number" min="1" value={form.averageVisit} onChange={updateField} /></label>
                  <label className="active-toggle"><input name="isActive" type="checkbox" checked={form.isActive} onChange={updateField} /> Active place</label>
                  <section className="structured-fields full-width" aria-labelledby="ticket-prices-title">
                    <div className="structured-fields-heading"><h3 id="ticket-prices-title">Ticket prices</h3><span>Set an amount and currency for each ticket type.</span></div>
                    <div className="structured-field-grid">
                      {ticketTypes.map(({ key, label }) => (
                        <fieldset className="structured-field-group" key={key}>
                          <legend>{label}</legend>
                          <label>Amount<input type="number" min="0" step="any" value={form.ticketPrice[key].amount} onChange={(event) => updateStructuredField('ticketPrice', key, 'amount', event.target.value)} /></label>
                          <label>Currency<input value={form.ticketPrice[key].currency} onChange={(event) => updateStructuredField('ticketPrice', key, 'currency', event.target.value)} /></label>
                        </fieldset>
                      ))}
                    </div>
                  </section>
                  <section className="structured-fields full-width" aria-labelledby="opening-hours-title">
                    <div className="structured-fields-heading"><h3 id="opening-hours-title">Opening hours</h3><span>Enter opening and closing times for each day.</span></div>
                    <div className="structured-field-grid">
                      {weekdays.map((day) => (
                        <fieldset className="structured-field-group hours-field-group" key={day}>
                          <legend>{day.charAt(0).toUpperCase() + day.slice(1)}</legend>
                          <label>Open<input type="time" value={form.openingHours[day].open} onChange={(event) => updateStructuredField('openingHours', day, 'open', event.target.value)} /></label>
                          <label>Close<input type="time" value={form.openingHours[day].close} onChange={(event) => updateStructuredField('openingHours', day, 'close', event.target.value)} /></label>
                        </fieldset>
                      ))}
                    </div>
                  </section>
                </div>
                <div className="form-actions">
                  {!isCreatingPlace && <button
                    className="danger-button"
                    type="button"
                    onClick={deletePlace}
                    disabled={deletingPlace || savingPlace || uploading || Boolean(deletingDocument)}
                  >
                    {deletingPlace ? 'Deleting place...' : 'Delete place'}
                  </button>}
                  <button
                    className="primary-button"
                    type="submit"
                    disabled={savingPlace || deletingPlace || uploading || Boolean(deletingDocument)}
                  >
                    {savingPlace ? (isCreatingPlace ? 'Creating...' : 'Updating...') : (isCreatingPlace ? 'Create place' : 'Update place')}
                  </button>
                </div>
                <section className="documents-section" aria-labelledby="documents-title">
                  <div className="documents-heading">
                    <div><p className="eyebrow">KNOWLEDGE BASE</p><h3 id="documents-title">PDF documents</h3></div>
                    <span className="document-count">{form.documents.length}</span>
                  </div>
                  {!isCreatingPlace && form.documents.length ? (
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
                  ) : !isCreatingPlace ? <p className="muted-copy no-documents">No PDF documents for this place.</p> : null}
                  <div className="upload-row" aria-busy={uploading}>
                    <label className={`file-picker${uploading || deletingDocument ? ' is-disabled' : ''}`}>
                      {uploading ? 'Uploading...' : pendingUploadFiles.length
                        ? `Selected ${pendingUploadFiles.length} PDF file${pendingUploadFiles.length === 1 ? '' : 's'}`
                        : 'Upload PDF files'}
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

                          if (isCreatingPlace) {
                            setPendingUploadFiles(selectedFiles)
                            setPlaceError('')
                            setPlaceNotice('PDF files are ready and will upload after you create the place.')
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
                  {isCreatingPlace && <p className="muted-copy no-documents">Selected PDFs will be uploaded and indexed after the place is created.</p>}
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