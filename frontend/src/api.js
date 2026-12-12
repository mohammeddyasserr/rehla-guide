export async function apiRequest(path, { token, body, ...options } = {}) {
  const headers = new Headers(options.headers || {})
  if (token) headers.set('Authorization', `Bearer ${token}`)

  let requestBody = body
  if (body !== undefined && !(body instanceof FormData)) {
    headers.set('Content-Type', 'application/json')
    requestBody = JSON.stringify(body)
  }

  let response
  try {
    response = await fetch(`${import.meta.env.VITE_API_URL || ''}${path}`, {
      ...options,
      headers,
      body: requestBody,
    })
  } catch {
    throw new Error('Could not reach the Rehla API. Check that the backend is running.')
  }

  const payload = response.status === 204 ? null : await response.json().catch(() => null)
  if (!response.ok) {
    const detail = payload?.detail
    const message = Array.isArray(detail)
      ? detail.map((item) => item.msg).join(', ')
      : detail || payload?.message || `Request failed (${response.status}).`
    const error = new Error(message)
    error.status = response.status
    throw error
  }
  return payload
}

export function getErrorMessage(error) {
  return error instanceof Error ? error.message : 'Something went wrong.'
}