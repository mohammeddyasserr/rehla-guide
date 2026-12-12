/*
 * Shared Egyptian-inspired visual assets.
 * All artwork is inline SVG so the redesign has no image-hosting dependency.
 */

export function WingedEmblem({ className = '' }) {
  return (
    <svg className={className} viewBox="0 0 120 54" role="img" aria-label="RehlaAI winged sun emblem">
      <defs>
        <linearGradient id="emblemGold" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#F0CE83" />
          <stop offset=".45" stopColor="#D4A44D" />
          <stop offset="1" stopColor="#9B6924" />
        </linearGradient>
        <linearGradient id="emblemGreen" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#1B5A4C" />
          <stop offset="1" stopColor="#0B302A" />
        </linearGradient>
      </defs>
      <g fill="none" stroke="url(#emblemGold)" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
        <path d="M43 25C30 19 19 19 7 25c10 1 15 5 19 10 5-3 10-5 17-6Z" fill="url(#emblemGreen)" />
        <path d="M77 25c13-6 24-6 36 0-10 1-15 5-19 10-5-3-10-5-17-6Z" fill="url(#emblemGreen)" />
        <path d="M13 26c9 1 16 4 22 9M18 22c8 2 14 5 19 9M107 26c-9 1-16 4-22 9M102 22c-8 2-14 5-19 9" opacity=".8" />
        <path d="M42 20c5-8 12-12 18-12s13 4 18 12c-6-2-12-3-18-3s-12 1-18 3Z" fill="url(#emblemGold)" />
        <circle cx="60" cy="25" r="8.2" fill="url(#emblemGreen)" />
        <circle cx="60" cy="25" r="4.2" fill="url(#emblemGold)" />
        <path d="M60 14v-5M56 10h8" />
        <path d="M44 36c5 4 10 6 16 6s11-2 16-6" opacity=".8" />
      </g>
      <g fill="url(#emblemGold)">
        <circle cx="60" cy="17" r="1.2" />
        <circle cx="53" cy="19" r="1" />
        <circle cx="67" cy="19" r="1" />
      </g>
    </svg>
  )
}

export function RehlaLogo({ light = false, compact = false, tagline = false, className = '' }) {
  return (
    <span className={`rehla-logo${light ? ' is-light' : ''}${compact ? ' is-compact' : ''} ${className}`.trim()}>
      <WingedEmblem className="rehla-logo-emblem" />
      <span className="rehla-logo-copy">
        <span className="rehla-logo-word">Rehla<span>AI</span></span>
        {tagline && <span className="rehla-logo-tagline">Your Egypt Travel Companion</span>}
      </span>
    </span>
  )
}

export function PharaohAvatar({ className = '' }) {
  return (
    <svg className={className} viewBox="0 0 80 80" role="img" aria-label="RehlaAI guide avatar">
      <defs>
        <linearGradient id="pharaohGold" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#F2D391" />
          <stop offset=".55" stopColor="#D4A44D" />
          <stop offset="1" stopColor="#8E5E1F" />
        </linearGradient>
        <radialGradient id="pharaohBg" cx=".35" cy=".25" r="1">
          <stop offset="0" stopColor="#1F5C4E" />
          <stop offset="1" stopColor="#0B302A" />
        </radialGradient>
      </defs>
      <circle cx="40" cy="40" r="38" fill="url(#pharaohBg)" stroke="url(#pharaohGold)" strokeWidth="2" />
      <g fill="none" stroke="url(#pharaohGold)" strokeLinecap="round" strokeLinejoin="round">
        <path d="M27 26c2-8 7-13 14-13 8 0 14 5 16 14l-3 9-5 6H32l-5-7Z" fill="#123F35" />
        <path d="M18 39c-4-8-4-14-1-19l8 6 3 10M62 39c4-8 4-14 1-19l-8 6-3 10" fill="#184C40" />
        <path d="M33 39c0-5 3-8 7-8s7 3 7 8v8c0 5-3 8-7 8s-7-3-7-8Z" fill="#D9B174" />
        <path d="M40 33v-8M35 31l-2-6M45 31l2-6" />
        <path d="M34 43c2 1 4 1 6 0M46 43c-2 1-4 1-6 0" />
        <path d="M37 48c1 2 2 2 3 2s2 0 3-2" />
        <path d="M31 54c5 3 13 3 18 0" />
        <path d="M33 58v7M47 58v7M29 65h22" />
      </g>
      <path d="M25 28c5-10 25-10 30 0" fill="none" stroke="#F0CE83" strokeWidth="2" opacity=".8" />
      <g fill="#D4A44D" opacity=".9">
        <circle cx="33" cy="24" r="1.1" />
        <circle cx="40" cy="21" r="1.1" />
        <circle cx="47" cy="24" r="1.1" />
      </g>
    </svg>
  )
}

export function TravellerAvatar({ className = '' }) {
  return (
    <svg className={className} viewBox="0 0 80 80" role="img" aria-label="Traveller avatar">
      <defs>
        <linearGradient id="travellerGold" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#F1D18C" />
          <stop offset="1" stopColor="#B17B2E" />
        </linearGradient>
      </defs>
      <circle cx="40" cy="40" r="38" fill="#0B302A" stroke="url(#travellerGold)" strokeWidth="2" />
      <circle cx="40" cy="30" r="11" fill="none" stroke="url(#travellerGold)" strokeWidth="2" />
      <path d="M20 63c2-11 9-17 20-17s18 6 20 17" fill="none" stroke="url(#travellerGold)" strokeWidth="2" strokeLinecap="round" />
      <path d="M27 24c4-7 22-7 26 0" fill="none" stroke="#D4A44D" strokeWidth="1.4" opacity=".75" />
    </svg>
  )
}

export function PyramidMark({ className = '' }) {
  return (
    <svg className={className} viewBox="0 0 48 48" aria-hidden="true">
      <path d="M24 8 42 40H6Z" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" />
      <path d="M24 8v32M15 24h18M10 32h28" fill="none" stroke="currentColor" strokeWidth="1.2" opacity=".75" />
    </svg>
  )
}

export function ConversationIcon({ className = '' }) {
  return (
    <svg className={className} viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
      <path d="M4 5.5h16v11H9l-5 4v-15Z" />
      <path d="M8 10h8M8 13h5" opacity=".75" />
    </svg>
  )
}

export function SendIcon({ className = '' }) {
  return (
    <svg className={className} viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d="m3 11 18-7-7 18-2.4-7.6L3 11Z" />
      <path d="m11.6 14.4 4.2-4.2" />
    </svg>
  )
}

export function SparkleIcon({ className = '' }) {
  return (
    <svg className={className} viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
      <path d="M12 3c.6 4.5 2.5 6.4 7 7-4.5.6-6.4 2.5-7 7-.6-4.5-2.5-6.4-7-7 4.5-.6 6.4-2.5 7-7Z" />
      <path d="M19 15c.3 2 1.2 2.9 3 3-1.8.1-2.7 1-3 3-.3-2-1.2-2.9-3-3 1.8-.1 2.7-1 3-3Z" />
    </svg>
  )
}

export function UserIcon({ className = '' }) {
  return (
    <svg className={className} viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round">
      <circle cx="12" cy="8" r="3.4" />
      <path d="M4.8 20c.7-4 3.2-6 7.2-6s6.5 2 7.2 6" />
    </svg>
  )
}

export function MailIcon({ className = '' }) {
  return (
    <svg className={className} viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
      <rect x="3" y="5" width="18" height="14" rx="2" />
      <path d="m4 7 8 6 8-6" />
    </svg>
  )
}

export function LockIcon({ className = '' }) {
  return (
    <svg className={className} viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round">
      <rect x="5" y="10" width="14" height="10" rx="2" />
      <path d="M8 10V7a4 4 0 0 1 8 0v3M12 14v3" />
    </svg>
  )
}

export function EyeIcon({ open = true, className = '' }) {
  return (
    <svg className={className} viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round">
      <path d="M2.5 12S6 6.5 12 6.5 21.5 12 21.5 12 18 17.5 12 17.5 2.5 12 2.5 12Z" />
      <circle cx="12" cy="12" r="2.7" />
      {!open && <path d="m4 4 16 16" />}
    </svg>
  )
}

export function SearchIcon({ className = '' }) {
  return (
    <svg className={className} viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round">
      <circle cx="11" cy="11" r="6.5" />
      <path d="m16 16 4.5 4.5" />
    </svg>
  )
}

export function PlusIcon({ className = '' }) {
  return (
    <svg className={className} viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
      <path d="M12 5v14M5 12h14" />
    </svg>
  )
}

export function ArrowIcon({ className = '' }) {
  return (
    <svg className={className} viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
      <path d="M5 12h14M13 6l6 6-6 6" />
    </svg>
  )
}

export function HeaderDunes() {
  return (
    <svg className="header-dunes" viewBox="0 0 260 64" aria-hidden="true" fill="none">
      <path d="M2 52c22-2 37-17 55-17 20 0 32 12 48 12 17 0 22-11 38-11 15 0 25 7 38 7 16 0 29-12 44-12 13 0 23 5 35 12" stroke="currentColor" strokeWidth="1.2" opacity=".55" />
      <path d="M148 49 176 22l28 27Z" fill="currentColor" opacity=".2" />
      <path d="M176 22v27M163 35h26" stroke="currentColor" strokeWidth="1" opacity=".6" />
      <path d="M214 47c2-10 8-15 14-13 5 2 7 7 7 14M224 34c-2-4-1-7 1-9M227 34c3-2 5-1 7 1" stroke="currentColor" strokeWidth="1.2" opacity=".65" />
      <path d="M16 55h230" stroke="currentColor" strokeWidth="1" opacity=".45" />
    </svg>
  )
}
