import { useEffect, useState } from 'react'
import AdminWorkspace from './AdminWorkspace.jsx'
import UserWorkspace from './UserWorkspace.jsx'
import { apiRequest } from './api.js'
import {
  ArrowIcon,
  EyeIcon,
  LockIcon,
  MailIcon,
  RehlaLogo,
  UserIcon,
  WingedEmblem,
} from './EgyptianArt.jsx'
import './App.css'

const SESSION_KEY = 'rehla-guide-session'

// Only an explicit authorization rejection should end the session. A backend
// restart produces a network error; logging the user out for that loses the
// conversations the server still has.
export function isSessionRejection(error) {
  return error?.status === 401 || error?.status === 403
}

export default function App() {
  const [session, setSession] = useState(() => {
    try {
      return JSON.parse(localStorage.getItem(SESSION_KEY) || 'null')
    } catch {
      localStorage.removeItem(SESSION_KEY)
      return null
    }
  })
  const [checkingSession, setCheckingSession] = useState(Boolean(session?.access_token))
  const [authMode, setAuthMode] = useState('login')
  const [authError, setAuthError] = useState('')
  const [notice, setNotice] = useState('')
  const [showPassword, setShowPassword] = useState(false)

  useEffect(() => {
    if (!session?.access_token) return

    apiRequest('/auth/me', { token: session.access_token })
      .then((user) => {
        const restoredSession = { ...session, user }
        localStorage.setItem(SESSION_KEY, JSON.stringify(restoredSession))
        setSession(restoredSession)
      })
      .catch((error) => {
        if (isSessionRejection(error)) {
          localStorage.removeItem(SESSION_KEY)
          setSession(null)
        }
      })
      .finally(() => setCheckingSession(false))
  }, [])

  async function handleLogin(event) {
    event.preventDefault()
    setAuthError('')
    const formData = new FormData(event.currentTarget)
    try {
      const result = await apiRequest('/auth/login', {
        method: 'POST',
        body: { email: formData.get('email'), password: formData.get('password') },
      })
      const nextSession = { access_token: result.access_token, user: result.user }
      localStorage.setItem(SESSION_KEY, JSON.stringify(nextSession))
      setSession(nextSession)
    } catch (error) {
      setAuthError(error.message)
    }
  }

  async function handleSignup(event) {
    event.preventDefault()
    setAuthError('')
    const formData = new FormData(event.currentTarget)
    try {
      await apiRequest('/auth/signup', {
        method: 'POST',
        body: {
          name: formData.get('name'),
          email: formData.get('email'),
          password: formData.get('password'),
        },
      })
      setAuthMode('login')
      setNotice('Account created. Sign in to continue.')
    } catch (error) {
      setAuthError(error.message)
    }
  }

  function signOut() {
    localStorage.removeItem(SESSION_KEY)
    setSession(null)
    setAuthMode('login')
    setNotice('')
  }

  function switchAuthMode() {
    setAuthMode(authMode === 'login' ? 'signup' : 'login')
    setAuthError('')
    setNotice('')
    setShowPassword(false)
  }

  if (checkingSession) {
    return (
      <main className="session-check">
        <WingedEmblem />
        <p>Checking your session...</p>
      </main>
    )
  }

  if (!session?.access_token) {
    const isLogin = authMode === 'login'

    return (
      <main className="auth-screen">
        <aside className="auth-visual" aria-label="RehlaAI Egyptian travel inspiration">
          <span className="auth-visual-frame" aria-hidden="true" />
          <div className="auth-visual-top">
            <RehlaLogo light tagline />
            <span className="auth-visual-badge">Cairo · Giza · Luxor</span>
          </div>
          <div className="auth-visual-copy">
            <p className="eyebrow on-dark">A new way to see Egypt</p>
            <h2>
              Ancient wonders.
              <br />
              <em>Intelligent journeys.</em>
            </h2>
            <p>
              From the pyramids at first light to a quiet Nile sunset, RehlaAI shapes
              every day around your pace, your budget, and your curiosity.
            </p>
            <ul className="auth-highlights">
              <li>Personalised itineraries</li>
              <li>Arabic &amp; English</li>
              <li>Local, verified detail</li>
            </ul>
          </div>
          <figure className="auth-postcard">
            <img
              src="/images/egypt-pyramids.jpg"
              alt="The Great Pyramid of Giza under a desert sky"
              loading="lazy"
            />
            <figcaption>Giza Plateau, Egypt</figcaption>
          </figure>
        </aside>

        <div className="auth-panel-wrap">
          <section className="auth-panel" aria-labelledby="auth-title">
            <span className="auth-corner is-top-left" aria-hidden="true" />
            <span className="auth-corner is-top-right" aria-hidden="true" />
            <span className="auth-corner is-bottom-left" aria-hidden="true" />
            <span className="auth-corner is-bottom-right" aria-hidden="true" />

            <div className="auth-brand">
              <RehlaLogo compact />
              <span className="auth-brand-note">
                Cairo, Egypt
                <br />
                Est. 2026
              </span>
            </div>

            <p className="eyebrow auth-eyebrow">{isLogin ? 'Traveller sign in' : 'New traveller'}</p>
            <h1 id="auth-title">{isLogin ? 'Welcome back.' : 'Begin your journey.'}</h1>
            <p className="auth-intro">
              {isLogin
                ? 'Sign in to pick up where your journey left off.'
                : 'Create an account to start planning your next Egyptian adventure.'}
            </p>

            {notice && <p className="notice" role="status">{notice}</p>}
            {authError && <p className="error-message" role="alert">{authError}</p>}

            <form className="auth-form" onSubmit={isLogin ? handleLogin : handleSignup}>
              {!isLogin && (
                <label className="auth-field" htmlFor="auth-name">
                  <span className="auth-field-label">Full name</span>
                  <span className="auth-input">
                    <UserIcon />
                    <input
                      id="auth-name"
                      name="name"
                      type="text"
                      autoComplete="name"
                      placeholder="Your name"
                      required
                      maxLength={100}
                    />
                  </span>
                </label>
              )}

              <label className="auth-field" htmlFor="auth-email">
                <span className="auth-field-label">Email address</span>
                <span className="auth-input">
                  <MailIcon />
                  <input
                    id="auth-email"
                    name="email"
                    type="email"
                    autoComplete="email"
                    placeholder="you@example.com"
                    required
                  />
                </span>
              </label>

              <label className="auth-field" htmlFor="auth-password">
                <span className="auth-field-label">
                  Password
                  {!isLogin && <span className="auth-field-hint">8+ characters</span>}
                </span>
                <span className="auth-input">
                  <LockIcon />
                  <input
                    id="auth-password"
                    name="password"
                    type={showPassword ? 'text' : 'password'}
                    autoComplete={isLogin ? 'current-password' : 'new-password'}
                    placeholder={isLogin ? 'Enter your password' : 'Create a password'}
                    minLength={isLogin ? 1 : 8}
                    required
                  />
                  <button
                    className="auth-eye"
                    type="button"
                    onClick={() => setShowPassword((visible) => !visible)}
                    aria-label={showPassword ? 'Hide password' : 'Show password'}
                    aria-pressed={showPassword}
                  >
                    <EyeIcon open={showPassword} />
                  </button>
                </span>
              </label>

              <button className="primary-button auth-submit" type="submit">
                <span>{isLogin ? 'Sign in' : 'Sign up'}</span>
                <ArrowIcon />
              </button>
            </form>

            <p className="auth-switch">
              {isLogin ? "Don't have an account?" : 'Already have an account?'}{' '}
              <button className="text-button" type="button" onClick={switchAuthMode}>
                {isLogin ? 'Sign up' : 'Sign in'}
              </button>
            </p>

            <p className="auth-security">
              <LockIcon />
              Your account is private. We only use your details to personalise your trip.
            </p>
          </section>

          <p className="auth-footnote">Crafted for curious travellers · Egypt</p>
        </div>
      </main>
    )
  }

  return session.user.role === 'admin'
    ? <AdminWorkspace session={session} onSignOut={signOut} />
    : <UserWorkspace session={session} onSignOut={signOut} />
}
