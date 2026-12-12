import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { ItineraryView } from '../UserWorkspace.jsx'

test('a knowledge answer shows its sources without an itinerary', () => {
  render(
    <ItineraryView
      tripPlan={null}
      budgetSummary={null}
      warnings={[]}
      citations={[
        {
          doc_id: 'karnak_001::practical::0',
          source: { source_file: 'rehlaai_rag_data_enhanced.json' },
          score: 0.5,
          excerpt: 'Opening hours 07:00-17:00',
        },
      ]}
      lang="en"
    />
  )

  expect(screen.getByText(/Sources \(1\)/)).toBeInTheDocument()
  expect(screen.getByText(/karnak_001::practical::0/)).toBeInTheDocument()
  // The PDF action belongs to itineraries, not to plain knowledge answers.
  expect(screen.queryByRole('button', { name: 'Save PDF' })).not.toBeInTheDocument()
})

test('nothing is rendered when there is no structured content', () => {
  const { container } = render(
    <ItineraryView tripPlan={null} budgetSummary={null} warnings={[]} citations={[]} lang="en" />
  )

  expect(container).toBeEmptyDOMElement()
})
