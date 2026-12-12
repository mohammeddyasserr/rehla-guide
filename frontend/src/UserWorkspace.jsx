import { useEffect, useRef, useState } from 'react'
import { apiRequest, getErrorMessage } from './api.js'
import Markdown from './Markdown.jsx'
import {
  HeaderDunes,
  PharaohAvatar,
  PlusIcon,
  RehlaLogo,
  SendIcon,
  WingedEmblem,
} from './EgyptianArt.jsx'

const UI_LANGUAGE_KEY = 'rehla-guide-ui-language'

function formatChatDate(value, lang = 'en') {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return lang === 'ar' ? 'التاريخ غير متاح' : 'Date unavailable'
  return new Intl.DateTimeFormat(lang === 'ar' ? 'ar-EG' : undefined, {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(date)
}

function isArabic(text) {
  return /[\u0600-\u06FF]/.test(text || '')
}

function formatMoney(value, currency) {
  if (value === null || value === undefined || value === '') return null
  const number = Number(value)
  if (Number.isNaN(number)) return null
  return `${number.toLocaleString(undefined, { maximumFractionDigits: 2 })} ${currency || ''}`.trim()
}

function formatDual(value, currency, egpValue, lang) {
  const primary = formatMoney(value, currency)
  if (!primary) return null
  const egp = formatMoney(egpValue, 'EGP')
  if (!egp || String(currency || '').toUpperCase() === 'EGP') return primary
  return `${primary} (${lang === 'ar' ? '≈' : '≈'} ${egp})`
}

const RATE_SOURCE_KEYS = {
  frankfurter: 'rateSourceFrankfurter',
  configured_fallback: 'rateSourceConfiguredFallback',
  provided: 'rateSourceProvided',
  identity: 'rateSourceIdentity',
}

function formatStopPrice(stop, currency, rateQuote) {
  if (stop?.price === null || stop?.price === undefined) return null
  const price = Number(stop.price)
  if (Number.isNaN(price)) return null
  const priceCurrency = String(stop.currency || currency || '').toUpperCase()
  const rate = Number(rateQuote?.rate)
  if (priceCurrency === 'EGP' && rate > 0 && currency && currency !== 'EGP') {
    return `${price.toLocaleString(undefined, { maximumFractionDigits: 2 })} EGP (≈ ${(price / rate).toLocaleString(undefined, { maximumFractionDigits: 2 })} ${currency})`
  }
  if (priceCurrency === String(currency || '').toUpperCase() && rate > 0 && priceCurrency !== 'EGP') {
    return `${price.toLocaleString(undefined, { maximumFractionDigits: 2 })} ${currency} (≈ ${(price * rate).toLocaleString(undefined, { maximumFractionDigits: 2 })} EGP)`
  }
  return `${price.toLocaleString(undefined, { maximumFractionDigits: 2 })} ${priceCurrency}`.trim()
}

async function loadAllChats(token) {
  const pageSize = 100
  const allChats = []
  let offset = 0
  while (true) {
    const page = await apiRequest(`/chats?limit=${pageSize}&offset=${offset}`, { token })
    allChats.push(...page)
    offset += page.length
    if (page.length < pageSize) return allChats
  }
}

const COPY = {
  en: {
    journeys: 'YOUR JOURNEYS',
    conversations: 'Conversations',
    newChatTitle: 'Start a new chat',
    loadingConversations: 'Loading conversations...',
    emptySidebar: 'Your conversations will appear here.',
    newConversation: 'New conversation',
    signOut: 'Sign out',
    tripPlanning: 'TRIP PLANNING',
    travelGuide: 'Your travel guide',
    whereGo: 'Where will you go?',
    assistantReady: 'Assistant ready',
    emptyTitle: 'Let’s plan something memorable.',
    emptyBody: 'Tell your guide where you want to go, when you’re traveling, or what you love to do.',
    loadingMessages: 'Loading messages...',
    you: 'You',
    guide: 'Rehla Guide',
    thinking: 'Your guide is thinking...',
    placeholder: 'Ask about a destination, dates, or activities...',
    send: 'Send',
    sending: 'Sending...',
    hint: 'Enter to send · Shift + Enter for a new line',
    itinerary: 'Itinerary',
    budget: 'Budget',
    budgetLimit: 'Budget limit',
    confirmed: 'Confirmed',
    estimated: 'Known estimate',
    localEquivalent: 'Local equivalent',
    perPerson: 'Per person',
    groupTotal: 'Group total',
    confirmedTotal: 'Confirmed total',
    priceBasis: 'Prices are per person',
    travelers: 'travelers',
    rateLine: 'Exchange rate',
    rateSourceFrankfurter: 'Frankfurter',
    rateSourceConfiguredFallback: 'configured fallback',
    rateSourceProvided: 'provided rate',
    rateSourceIdentity: 'same currency',
    approximate: 'approximate',
    budgetWithin: 'within budget by',
    budgetOver: 'over budget by',
    noBudget: 'No budget was provided; totals only.',
    exclusions: 'Not included: hotels, food, inter-city transport, and activities with unknown prices.',
    partialBudget: 'Some costs are unknown; this total is partial.',
    unknownCosts: 'Costs not confirmed',
    warnings: 'Warnings',
    sources: 'Sources',
    day: 'Day',
    visitDuration: 'Visit',
    travel: 'Travel',
    minutes: 'min',
    unknown: 'unknown',
    open: 'Open hours known',
    outsideHours: 'Outside known hours',
    hoursUnknown: 'Opening hours unconfirmed',
    backAtHotel: 'Back at starting point',
    baseCity: 'Base',
    travelSource: 'Travel source',
    noStops: 'No visits scheduled.',
    activity: 'Activity',
    optional: 'optional',
    transfer: 'Transfer',
    lunchBreak: 'Lunch',
    dayWindow: 'Day window',
    items: 'items',
    priceUnavailable: 'price unavailable',
    droppedPlaces: 'Places left out',
    language: 'العربية',
    errorGeneric: 'Something went wrong.',
    unavailable: 'Assistant unavailable',
    suggestionsLabel: 'Try asking',
    suggestions: [
      'Plan three days in Cairo',
      'A Nile itinerary on a mid-range budget',
      'When is the best time to visit Luxor?',
    ],
    atelier: 'RehlaAI travel atelier',
    role: 'Traveller',
  },
  ar: {
    journeys: 'رحلاتك',
    conversations: 'المحادثات',
    newChatTitle: 'ابدأ محادثة جديدة',
    loadingConversations: 'جارٍ تحميل المحادثات...',
    emptySidebar: 'ستظهر محادثاتك هنا.',
    newConversation: 'محادثة جديدة',
    signOut: 'تسجيل الخروج',
    tripPlanning: 'تخطيط الرحلة',
    travelGuide: 'دليلك السياحي',
    whereGo: 'إلى أين ستذهب؟',
    assistantReady: 'المساعد جاهز',
    emptyTitle: 'لنخطط لرحلة لا تُنسى.',
    emptyBody: 'أخبر دليلك بالوجهة أو موعد السفر أو ما تحب فعله.',
    loadingMessages: 'جارٍ تحميل الرسائل...',
    you: 'أنت',
    guide: 'دليل رحلة',
    thinking: 'دليلك يفكر الآن...',
    placeholder: 'اسأل عن وجهة أو مواعيد أو أنشطة...',
    send: 'إرسال',
    sending: 'جارٍ الإرسال...',
    hint: 'Enter للإرسال · Shift + Enter لسطر جديد',
    itinerary: 'خطة الرحلة',
    budget: 'الميزانية',
    budgetLimit: 'حد الميزانية',
    confirmed: 'مؤكد',
    estimated: 'تقدير من الأسعار المعروفة',
    localEquivalent: 'ما يعادلها بالعملة المحلية',
    perPerson: 'للفرد',
    groupTotal: 'إجمالي المجموعة',
    confirmedTotal: 'الإجمالي المؤكد',
    priceBasis: 'الأسعار للفرد الواحد',
    travelers: 'مسافر',
    rateLine: 'سعر الصرف',
    rateSourceFrankfurter: 'Frankfurter',
    rateSourceConfiguredFallback: 'سعر احتياطي مُعدّ',
    rateSourceProvided: 'سعر مُقدّر',
    rateSourceIdentity: 'نفس العملة',
    approximate: 'تقريبي',
    budgetWithin: 'أقل من الميزانية بـ',
    budgetOver: 'أعلى من الميزانية بـ',
    noBudget: 'لم تُحدد ميزانية؛ تُعرض الإجماليات فقط.',
    exclusions: 'غير مشمول: الإقامة والطعام والانتقال بين المدن والأنشطة ذات الأسعار غير المعروفة.',
    partialBudget: 'بعض التكاليف غير معروفة؛ هذا الإجمالي جزئي.',
    unknownCosts: 'تكاليف غير مؤكدة',
    warnings: 'تنبيهات',
    sources: 'المصادر',
    day: 'اليوم',
    visitDuration: 'الزيارة',
    travel: 'الانتقال',
    minutes: 'دقيقة',
    unknown: 'غير معروف',
    open: 'مواعيد العمل معروفة',
    outsideHours: 'خارج المواعيد المعروفة',
    hoursUnknown: 'مواعيد العمل غير مؤكدة',
    backAtHotel: 'العودة إلى نقطة البداية',
    baseCity: 'مقر الإقامة',
    travelSource: 'مصدر وقت الانتقال',
    noStops: 'لا توجد زيارات مجدولة.',
    activity: 'نشاط',
    optional: 'اختياري',
    transfer: 'انتقال',
    lunchBreak: 'غداء',
    dayWindow: 'نافذة اليوم',
    items: 'عناصر',
    priceUnavailable: 'السعر غير متاح',
    droppedPlaces: 'أماكن لم تُدرج',
    language: 'English',
    errorGeneric: 'حدث خطأ ما.',
    unavailable: 'المساعد غير متاح',
    suggestionsLabel: 'جرّب أن تسأل',
    suggestions: [
      'خطّط لثلاثة أيام في القاهرة',
      'رحلة نيلية بميزانية متوسطة',
      'ما أفضل وقت لزيارة الأقصر؟',
    ],
    atelier: 'أتيليه رحلة',
    role: 'مسافر',
  },
}

function Badge({ tone = 'neutral', children }) {
  return <span className={`status-badge ${tone}`}>{children}</span>
}

export function ItineraryView({ tripPlan, budgetSummary, warnings, citations, lang }) {
  const copy = COPY[lang]
  const days = Array.isArray(tripPlan?.days) ? tripPlan.days : []
  const currency = budgetSummary?.currency || ''
  const egpCurrency = budgetSummary?.egp_currency || 'EGP'
  const travelerCount = Number(budgetSummary?.traveler_count || 1) || 1
  const groupValue = budgetSummary?.group_total ?? budgetSummary?.estimated_total ?? budgetSummary?.estimated_total_cost
  const groupEgp = budgetSummary?.group_total_egp
  const perPerson = formatDual(budgetSummary?.per_person_total, currency, budgetSummary?.per_person_total_egp, lang)
  const group = formatDual(groupValue, currency, groupEgp, lang)
  const confirmed = formatDual(budgetSummary?.confirmed_total, currency, budgetSummary?.confirmed_total_egp, lang)
  const limitValue = budgetSummary?.budget_limit ?? budgetSummary?.total_budget ?? budgetSummary?.budget_amount
  const limit = formatDual(limitValue, currency, budgetSummary?.budget_limit_egp, lang)
  const gap = budgetSummary?.budget_gap
  const overBudget = Boolean(budgetSummary?.over_budget)
  const remaining = formatDual(
    budgetSummary?.budget_remaining,
    currency,
    budgetSummary?.budget_remaining_egp,
    lang,
  )
  const rateQuote = budgetSummary?.rate_quote
  const rateSource = rateQuote
    ? copy[RATE_SOURCE_KEYS[rateQuote.source] || 'rateSourceProvided'] || rateQuote.source
    : ''
  const rateLine = rateQuote && currency
    ? `1 ${rateQuote.from_currency || currency} = ${rateQuote.rate} ${rateQuote.to_currency || egpCurrency} — ${rateSource}, ${rateQuote.date}${rateQuote.approximate ? ` (${copy.approximate})` : ''}`
    : ''
  const activityUnknownCosts = days.flatMap((day) =>
    (Array.isArray(day?.stops) ? day.stops : [])
      .filter((stop) => stop && stop.kind === 'activity' && (stop.price === null || stop.price === undefined))
      .map((stop) => ({
        place_id: stop.place_id,
        place_name: stop.place_name || stop.name,
        components: ['activity_price'],
        optional: Boolean(stop.optional),
      }))
  )
  const unknownCosts = [
    ...(Array.isArray(budgetSummary?.unknown_costs) ? budgetSummary.unknown_costs : []),
    ...activityUnknownCosts,
  ]
  const allWarnings = Array.from(new Set([
    ...(Array.isArray(warnings) ? warnings : []),
    ...(Array.isArray(tripPlan?.warnings) ? tripPlan.warnings : []),
    ...(Array.isArray(budgetSummary?.budget_warnings) ? budgetSummary.budget_warnings : []),
  ])).slice(0, 3)
  const hasCitations = Array.isArray(citations) && citations.length > 0
  // Knowledge answers have no itinerary but must still show their sources.
  if (!tripPlan && !budgetSummary && allWarnings.length === 0 && !hasCitations) return null

  return (
    <div className="structured-result" dir={lang === 'ar' ? 'rtl' : 'ltr'}>
      {(tripPlan || budgetSummary) && (
        <div className="structured-actions">
          <button className="secondary-button small" type="button" onClick={() => window.print()}>
            {lang === 'ar' ? 'حفظ PDF' : 'Save PDF'}
          </button>
        </div>
      )}
      {budgetSummary && (
        <section className="result-card budget-card" aria-label={copy.budget}>
          <div className="result-card-heading">
            <h4>{copy.budget}</h4>
            {budgetSummary.price_complete === false && (
              <Badge tone="warning">{lang === 'ar' ? 'جزئية' : 'Partial'}</Badge>
            )}
          </div>
          <dl className="budget-figures">
            {limit && <div><dt>{copy.budgetLimit}</dt><dd>{limit}</dd></div>}
            {perPerson && <div><dt>{copy.perPerson}</dt><dd>{perPerson}</dd></div>}
            {group && <div><dt>{copy.groupTotal}</dt><dd>{group}</dd></div>}
            {confirmed && <div><dt>{copy.confirmedTotal}</dt><dd>{confirmed}</dd></div>}
          </dl>
          {rateLine && <p className="inline-warning" dir="ltr">{rateLine}</p>}
          <p className="muted-inline">
            {copy.priceBasis} ({copy.travelers}: {travelerCount})
          </p>
          {limit ? (
            <p className="muted-inline">
              {overBudget
                ? `${copy.budgetOver} ${formatDual(Math.abs(Number(gap || 0)), currency, budgetSummary?.budget_gap_egp, lang) || ''}`
                : `${copy.budgetWithin} ${remaining || ''}`}
            </p>
          ) : <p className="muted-inline">{copy.noBudget}</p>}
          {budgetSummary.price_complete === false && <p className="inline-warning">{copy.partialBudget}</p>}
          <p className="muted-inline">{copy.exclusions}</p>
          {unknownCosts.length > 0 && (
            <div className="unknown-costs">
              <strong>{copy.unknownCosts}</strong>
              <ul>
                {unknownCosts.map((item, index) => (
                  <li key={`${item.place_id || 'cost'}-${index}`}>
                    {item.place_name || item.place_id}
                    {item.included === false && (
                      <span className="muted-inline">{lang === 'ar' ? ' (مستبعد)' : ' (excluded)'}</span>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>
      )}

      {days.length > 0 && (
        <section className="result-card itinerary-card" aria-label={copy.itinerary}>
          <div className="result-card-heading">
            <h4>{copy.itinerary}</h4>
            {tripPlan?.travel_source && (
              <span className="muted-inline">{copy.travelSource}: {tripPlan.travel_source}</span>
            )}
          </div>
          <ol className="day-list">
            {days.map((day) => (
              <li className="day-block" key={`${day.day}-${day.date}`}>
                <div className="day-heading">
                  <strong>{copy.day} {day.day}</strong>
                  {day.base_city && <span className="muted-inline">{copy.baseCity}: {day.base_city}</span>}
                  <time dateTime={day.date}>{day.date}</time>
                  {day.start_time && day.end_time && (
                    <span className="muted-inline" dir="ltr">{day.start_time}–{day.end_time}</span>
                  )}
                  {typeof day.item_count === 'number' && (
                    <span className="muted-inline">{day.item_count} {copy.items}</span>
                  )}
                </div>
                {Array.isArray(day.stops) && day.stops.length > 0 ? (
                  <ol className="stop-list">
                    {day.stops.map((stop) => {
                      const kind = stop.kind || 'place'
                      const openingTone = stop.opening_status === 'outside_hours'
                        ? 'warning'
                        : stop.opening_status === 'unknown'
                          ? 'neutral'
                          : 'success'
                      const openingLabel = stop.opening_status === 'outside_hours'
                        ? copy.outsideHours
                        : stop.opening_status === 'unknown'
                          ? copy.hoursUnknown
                          : copy.open
                      if (kind === 'lunch') {
                        return (
                          <li className="stop-item" key={stop.place_id}>
                            <div className="stop-main">
                              <strong>{stop.place_name || copy.lunchBreak}</strong>
                              <span className="stop-times" dir="ltr">{stop.arrive} – {stop.leave}</span>
                            </div>
                          </li>
                        )
                      }
                      if (kind === 'transfer') {
                        return (
                          <li className="stop-item" key={stop.place_id}>
                            <div className="stop-main">
                              <strong>{stop.place_name || stop.name}</strong>
                              <span className="stop-times" dir="ltr">{stop.arrive} – {stop.leave}</span>
                            </div>
                            <div className="stop-meta">
                              <Badge tone="neutral">{copy.transfer}</Badge>
                              {stop.travel_from_prev_min !== null && stop.travel_from_prev_min !== undefined && (
                                <span>{copy.travel}: {stop.travel_from_prev_min} {copy.minutes}{stop.travel_source ? ` (${stop.travel_source})` : ''}</span>
                              )}
                            </div>
                            {stop.notes && <p className="muted-inline">{stop.notes}</p>}
                          </li>
                        )
                      }
                      const isActivity = kind === 'activity'
                      return (
                        <li className="stop-item" key={stop.place_id}>
                          <div className="stop-main">
                            <strong>{stop.place_name || stop.name || stop.place_id}</strong>
                            <span className="stop-times" dir="ltr">
                              {stop.arrive} – {stop.leave}
                            </span>
                          </div>
                          <div className="stop-meta">
                            {isActivity && <Badge tone="neutral">{copy.activity}</Badge>}
                            {isActivity && stop.optional && <span className="muted-inline">{copy.optional}</span>}
                            <span>{copy.visitDuration}: {stop.visit_duration ?? copy.unknown} {copy.minutes}</span>
                            {isActivity && (stop.price === null || stop.price === undefined) && (
                              <span className="muted-inline">{copy.priceUnavailable}</span>
                            )}
                            {isActivity && stop.price !== null && stop.price !== undefined && (
                              <span>{formatStopPrice(stop, currency, rateQuote)}</span>
                            )}
                            <span>
                              {copy.travel}: {stop.travel_from_prev_min === null || stop.travel_from_prev_min === undefined
                                ? copy.unknown
                                : `${stop.travel_from_prev_min} ${copy.minutes}`}
                              {stop.travel_source ? ` (${stop.travel_source})` : ''}
                            </span>
                            {!isActivity && <Badge tone={openingTone}>{openingLabel}</Badge>}
                          </div>
                          {isActivity && stop.notes && <p className="muted-inline">{stop.notes}</p>}
                          {Array.isArray(stop.warnings) && stop.warnings.length > 0 && (
                            <ul className="stop-warnings">
                              {stop.warnings.map((warning) => <li key={warning}>{warning}</li>)}
                            </ul>
                          )}
                        </li>
                      )
                    })}
                  </ol>
                ) : <p className="muted-copy">{copy.noStops}</p>}
                {day.lunch && <p className="muted-inline">{copy.lunchBreak}: <span dir="ltr">{day.lunch}</span></p>}
                {day.back_at_hotel && (
                  <p className="back-at-hotel">{copy.backAtHotel}: {day.back_at_hotel}</p>
                )}
                {Array.isArray(day.warnings) && day.warnings.length > 0 && (
                  <ul className="day-warnings">
                    {day.warnings.map((warning) => <li key={warning}>{warning}</li>)}
                  </ul>
                )}
              </li>
            ))}
          </ol>
        </section>
      )}

      {Array.isArray(tripPlan?.dropped_places) && tripPlan.dropped_places.length > 0 && (
        <section className="result-card warning-card" aria-label={copy.droppedPlaces}>
          <h4>{copy.droppedPlaces}</h4>
          <ul>
            {tripPlan.dropped_places.map((item) => (
              <li key={item.place_id}>
                <strong>{item.name}</strong>{item.reason ? ` — ${item.reason}` : ''}
              </li>
            ))}
          </ul>
        </section>
      )}

      {allWarnings.length > 0 && (
        <section className="result-card warning-card" aria-label={copy.warnings}>
          <h4>{copy.warnings}</h4>
          <ul>{allWarnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>
        </section>
      )}

      {Array.isArray(citations) && citations.length > 0 && (
        <details className="result-card citation-card">
          <summary>{copy.sources} ({citations.length})</summary>
          <ul>
            {citations.map((citation, index) => (
              <li key={`${citation.doc_id || 'source'}-${index}`}>
                <strong>{citation.doc_id || citation.source_type || 'source'}</strong>
                {citation.source?.source_file && <span> — {citation.source.source_file}</span>}
                {typeof citation.score === 'number' && (
                  <span className="muted-inline"> · score {citation.score.toFixed(3)}</span>
                )}
                {citation.excerpt && <p>{citation.excerpt}</p>}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  )
}

export default function UserWorkspace({ session, onSignOut }) {
  const [chats, setChats] = useState([])
  const [activeChatId, setActiveChatId] = useState(null)
  const [messages, setMessages] = useState([])
  const [draft, setDraft] = useState('')
  const [loadingChats, setLoadingChats] = useState(true)
  const [loadingMessages, setLoadingMessages] = useState(false)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const [uiLanguage, setUiLanguage] = useState(() => localStorage.getItem(UI_LANGUAGE_KEY) || 'en')
  const activeChatRef = useRef(null)
  const historyRequestRef = useRef(0)
  const bottomRef = useRef(null)
  const composerRef = useRef(null)
  const copy = COPY[uiLanguage] || COPY.en

  function toggleLanguage() {
    const next = uiLanguage === 'ar' ? 'en' : 'ar'
    setUiLanguage(next)
    localStorage.setItem(UI_LANGUAGE_KEY, next)
  }

  // Keep the document itself in sync with the interface language so screen
  // readers and the browser see the correct lang/dir, not just the workspace.
  useEffect(() => {
    const root = document.documentElement
    const lang = uiLanguage === 'ar' ? 'ar' : 'en'
    root.lang = lang
    root.dir = lang === 'ar' ? 'rtl' : 'ltr'
    return () => {
      if (root.lang === lang) {
        root.lang = 'en'
        root.dir = 'ltr'
      }
    }
  }, [uiLanguage])

  function useSuggestion(suggestion) {
    setDraft(suggestion)
    composerRef.current?.focus()
  }

  useEffect(() => {
    loadAllChats(session.access_token)
      .then((items) => {
        setChats(items)
        if (items.length) openChat(items[0].chat_id)
      })
      .catch((requestError) => setError(getErrorMessage(requestError)))
      .finally(() => setLoadingChats(false))
  }, [session.access_token])

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [messages, sending])

  async function openChat(chatId) {
    activeChatRef.current = chatId
    setActiveChatId(chatId)
    setMessages([])
    setError('')
    setLoadingMessages(true)
    const requestId = ++historyRequestRef.current
    try {
      const history = await apiRequest(`/chats/${chatId}/messages?limit=500`, { token: session.access_token })
      if (historyRequestRef.current === requestId) setMessages(history)
    } catch (requestError) {
      if (historyRequestRef.current === requestId) setError(getErrorMessage(requestError))
    } finally {
      if (historyRequestRef.current === requestId) setLoadingMessages(false)
    }
  }

  function startNewChat() {
    historyRequestRef.current += 1
    activeChatRef.current = null
    setActiveChatId(null)
    setMessages([])
    setLoadingMessages(false)
    setError('')
  }

  async function sendMessage(event) {
    event.preventDefault()
    const message = draft.trim()
    if (!message || sending) return
    const requestChatId = activeChatRef.current
    const sentAt = new Date().toISOString()
    const userMessage = { id: `pending-${sentAt}`, role: 'user', content: message, created_at: sentAt }
    setDraft('')
    setError('')
    setSending(true)
    if (activeChatRef.current === requestChatId) {
      setMessages((current) => {
        const last = current[current.length - 1]
        // A retry of a failed turn must not add a second optimistic bubble
        // for the same pending user message.
        if (
          last &&
          last.role === 'user' &&
          last.content === message &&
          String(last.id).startsWith('pending-')
        ) {
          return current
        }
        return [...current, userMessage]
      })
    }

    try {
      const result = await apiRequest('/chats', {
        method: 'POST',
        token: session.access_token,
        body: { message, chat_id: requestChatId },
      })
      const responseMessage = {
        id: `response-${Date.now()}`,
        role: 'assistant',
        content: result.message,
        created_at: new Date().toISOString(),
        trip_plan: result.trip_plan || null,
        budget_summary: result.budget_summary || null,
        warnings: result.warnings || [],
        citations: result.citations || [],
        response_language: result.response_language || (isArabic(result.message) ? 'ar' : 'en'),
      }
      if (activeChatRef.current === requestChatId) {
        activeChatRef.current = result.chat_id
        setActiveChatId(result.chat_id)
        setMessages((current) => [...current, responseMessage])
      }
      setChats(await loadAllChats(session.access_token))
    } catch (requestError) {
      setError(getErrorMessage(requestError) || copy.errorGeneric)
    } finally {
      setSending(false)
    }
  }

  return (
    <main className={`workspace${uiLanguage === 'ar' ? ' rtl' : ''}`} dir={uiLanguage === 'ar' ? 'rtl' : 'ltr'}>
      <aside className="chat-sidebar" aria-label={copy.conversations}>
        <div className="sidebar-brand">
          <RehlaLogo light compact tagline />
        </div>
        <div className="sidebar-tools">
          <button className="quiet-button" type="button" onClick={toggleLanguage} aria-label="Switch interface language">
            {copy.language}
          </button>
          <button className="quiet-button" type="button" onClick={onSignOut}>{copy.signOut}</button>
        </div>
        <div className="new-chat-row">
          <button className="new-chat-button" type="button" onClick={startNewChat} aria-label={copy.newChatTitle} title={copy.newChatTitle}>
            <PlusIcon />
            <span>{copy.newConversation}</span>
          </button>
        </div>
        <div className="sidebar-heading">
          <div><p className="eyebrow">{copy.journeys}</p><h1>{copy.conversations}</h1></div>
        </div>
        <div className="chat-list" aria-live="polite">
          {loadingChats && <p className="muted-copy">{copy.loadingConversations}</p>}
          {!loadingChats && chats.length === 0 && <p className="empty-sidebar">{copy.emptySidebar}</p>}
          {chats.map((chat) => (
            <button
              className={`chat-link${activeChatId === chat.chat_id ? ' is-active' : ''}`}
              type="button"
              key={chat.chat_id}
              onClick={() => openChat(chat.chat_id)}
            >
              <span className="chat-link-title">{chat.title || chat.last_message_preview || copy.newConversation}</span>
              <time dateTime={chat.updated_at}>{formatChatDate(chat.updated_at, uiLanguage)}</time>
            </button>
          ))}
        </div>
        <div className="account-line">
          <span className="avatar-initial" aria-hidden="true">{(session.user.name || session.user.email || 'U')[0].toUpperCase()}</span>
          <span className="account-copy">
            <span className="account-name">{session.user.name || session.user.email}</span>
            <span className="account-role">{copy.role}</span>
          </span>
        </div>
      </aside>

      <section className="conversation-panel" aria-label="Conversation">
        <header className="conversation-header">
          <HeaderDunes />
          <div><p className="eyebrow">{copy.tripPlanning}</p><h2>{activeChatId ? copy.travelGuide : copy.whereGo}</h2></div>
          {activeChatId && (
            <span className={`connection-indicator${sending ? ' is-busy' : error ? ' is-error' : ''}`}>
              {sending ? copy.thinking : error ? copy.unavailable : copy.assistantReady}
            </span>
          )}
        </header>
        <div className="message-scroll" aria-live="polite" aria-busy={loadingMessages || sending}>
          {!activeChatId && messages.length === 0 && !loadingMessages && (
            <div className="conversation-empty">
              <span className="empty-mark" aria-hidden="true"><WingedEmblem /></span>
              <p className="eyebrow">{copy.atelier}</p>
              <h3>{copy.emptyTitle}</h3>
              <p>{copy.emptyBody}</p>
              <div className="suggestion-row" aria-label={copy.suggestionsLabel}>
                {copy.suggestions.map((suggestion) => (
                  <button
                    className="suggestion-chip"
                    type="button"
                    key={suggestion}
                    onClick={() => useSuggestion(suggestion)}
                  >
                    {suggestion}
                  </button>
                ))}
              </div>
            </div>
          )}
          {loadingMessages && <p className="center-status">{copy.loadingMessages}</p>}
          {messages.map((message) => {
            const messageLang = message.response_language || (isArabic(message.content) ? 'ar' : 'en')
            return (
              <article
                className={`message-row ${message.role === 'user' ? 'from-user' : 'from-assistant'}`}
                key={message.id}
              >
                {message.role === 'assistant' && (
                  <span className="message-avatar" aria-hidden="true">
                    <PharaohAvatar />
                  </span>
                )}
                <div className="message-stack">
                  <div className="message-bubble" dir={messageLang === 'ar' ? 'rtl' : 'ltr'}>
                    <div className="message-meta">
                      <strong>{message.role === 'user' ? copy.you : copy.guide}</strong>
                      {message.created_at && <time dateTime={message.created_at}>{formatChatDate(message.created_at, uiLanguage)}</time>}
                    </div>
                    {message.role === 'assistant' ? (
                      <Markdown text={message.content} className="message-markdown" />
                    ) : (
                      <p dir="auto">{message.content}</p>
                    )}
                  </div>
                  {message.role === 'assistant' && (
                    <ItineraryView
                      tripPlan={message.trip_plan}
                      budgetSummary={message.budget_summary}
                      warnings={message.warnings}
                      citations={message.citations}
                      lang={messageLang}
                    />
                  )}
                </div>
              </article>
            )
          })}
          {sending && <p className="center-status assistant-thinking">{copy.thinking}</p>}
          <div ref={bottomRef} />
        </div>
        <div className="composer-area">
          {error && <p className="error-message inline-error" role="alert">{error}</p>}
          <form className="message-composer" onSubmit={sendMessage}>
            <label className="visually-hidden" htmlFor="message-draft">{copy.placeholder}</label>
            <textarea
              id="message-draft"
              ref={composerRef}
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              placeholder={copy.placeholder}
              rows={2}
              maxLength={10000}
              dir="auto"
              disabled={sending}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && !event.shiftKey) {
                  event.preventDefault()
                  event.currentTarget.form.requestSubmit()
                }
              }}
            />
            <button className="send-button" type="submit" disabled={sending || !draft.trim()} aria-label={copy.send}>
              <span>{sending ? copy.sending : copy.send}</span>
              <SendIcon />
            </button>
          </form>
          <p className="composer-hint">{copy.hint}</p>
        </div>
      </section>
    </main>
  )
}
