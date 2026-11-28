import { useEffect, useState } from 'react'
import AdminWorkspace from './AdminWorkspace.jsx'
import UserWorkspace from './UserWorkspace.jsx'
import { apiRequest } from './api.js'
import './App.css'

const SESSION_KEY = 'rehla-guide-session'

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

  useEffect(() => {
    if (!session?.access_token) return

    apiRequest('/auth/me', { token: session.access_token })
      .then((user) => {
        const restoredSession = { ...session, user }
        localStorage.setItem(SESSION_KEY, JSON.stringify(restoredSession))
        setSession(restoredSession)
      })
      .catch(() => {
        localStorage.removeItem(SESSION_KEY)
        setSession(null)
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

  if (checkingSession) return <main className="session-check">Checking your session...</main>

  if (!session?.access_token) {
    return (
      <main className="auth-screen">
        <section className="auth-panel" aria-labelledby="auth-title">
          <div className="brand-mark" aria-hidden="true">R</div>
          <p className="eyebrow">REHLA GUIDE</p>
          <h1 id="auth-title">{authMode === 'login' ? 'Welcome back' : 'Create your account'}</h1>
          <p className="auth-intro">
            {authMode === 'login'
              ? 'Sign in to pick up where your journey left off.'
              : 'Create an account to start planning your next journey.'}
          </p>
          {notice && <p className="notice" role="status">{notice}</p>}
          {authError && <p className="error-message" role="alert">{authError}</p>}
          <form className="auth-form" onSubmit={authMode === 'login' ? handleLogin : handleSignup}>
            {authMode === 'signup' && (
              <label>Name<input name="name" type="text" autoComplete="name" required maxLength={100} /></label>
            )}
            <label>Email<input name="email" type="email" autoComplete="email" required /></label>
            <label>
              Password
              <input
                name="password"
                type="password"
                autoComplete={authMode === 'login' ? 'current-password' : 'new-password'}
                minLength={authMode === 'login' ? 1 : 8}
                required
              />
            </label>
            <button className="primary-button auth-submit" type="submit">
              {authMode === 'login' ? 'Sign in' : 'Sign up'}
            </button>
          </form>
          <p className="auth-switch">
            {authMode === 'login' ? "Don't have an account?" : 'Already have an account?'}{' '}
            <button
              className="text-button"
              type="button"
              onClick={() => {
                setAuthMode(authMode === 'login' ? 'signup' : 'login')
                setAuthError('')
                setNotice('')
              }}
            >
              {authMode === 'login' ? 'Sign up' : 'Sign in'}
            </button>
          </p>
        </section>
      </main>
    )
  }

  return session.user.role === 'admin'
    ? <AdminWorkspace session={session} onSignOut={signOut} />
    : <UserWorkspace session={session} onSignOut={signOut} />
}