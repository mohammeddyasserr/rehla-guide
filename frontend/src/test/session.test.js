import { afterEach, expect, test, vi } from 'vitest'
import { isSessionRejection } from '../App.jsx'
import { apiRequest } from '../api.js'

afterEach(() => {
  vi.unstubAllGlobals()
})

test('only explicit 401/403 responses end the session', () => {
  expect(isSessionRejection({ status: 401 })).toBe(true)
  expect(isSessionRejection({ status: 403 })).toBe(true)
  // A backend restart surfaces as a network error and must keep the user in.
  expect(isSessionRejection(new TypeError('Failed to fetch'))).toBe(false)
  expect(isSessionRejection(new Error('Could not reach the Rehla API.'))).toBe(false)
})

test('API errors carry the HTTP status used by the session check', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue({
      status: 401,
      ok: false,
      json: async () => ({ detail: 'expired token' }),
    })
  )

  await expect(apiRequest('/auth/me')).rejects.toMatchObject({
    status: 401,
    message: 'expired token',
  })
})

test('network failures are not mistaken for authorization failures', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))

  const error = await apiRequest('/auth/me').catch((reason) => reason)

  expect(error.status).toBeUndefined()
  expect(isSessionRejection(error)).toBe(false)
})
