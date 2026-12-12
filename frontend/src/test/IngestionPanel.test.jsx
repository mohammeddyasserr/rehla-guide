import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'

vi.mock('../api.js', () => ({
  apiRequest: vi.fn(),
  getErrorMessage: (error) => (error instanceof Error ? error.message : String(error)),
}))

import { apiRequest } from '../api.js'
import IngestionPanel from '../IngestionPanel.jsx'

beforeEach(() => {
  apiRequest.mockReset()
})

test('a successful preview resets the form and keeps the success notice', async () => {
  apiRequest.mockImplementation((path) => {
    if (path.startsWith('/admin/ingestion/batches?')) return Promise.resolve([])
    if (path === '/admin/ingestion/preview') {
      return Promise.resolve({
        batch_id: 'batch-1',
        source_name: 'places.json',
        source_format: 'json',
        status: 'previewed',
        idempotent_replay: false,
        counts: { total: 2, conflicts: 0 },
        items: [],
        report: {},
      })
    }
    return Promise.resolve({})
  })

  const { container } = render(<IngestionPanel token="test-token" />)
  const input = container.querySelector('input[type="file"]')
  const file = new File(['{"places": []}'], 'places.json', { type: 'application/json' })

  fireEvent.change(input, { target: { files: [file] } })
  fireEvent.click(screen.getByRole('button', { name: 'Preview upload' }))

  await waitFor(() => {
    expect(screen.getByRole('status')).toHaveTextContent('Preview ready: 2 records, 0 conflicts.')
  })
  // React nulls event.currentTarget after the handler yields; touching it later
  // used to throw "Cannot read properties of null (reading 'reset')".
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(screen.getByText('Choose a dataset file')).toBeInTheDocument()
})
