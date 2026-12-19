import { useState } from 'react'
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom'
import api from '../services/api'
import { useAuth } from '../context/AuthContext'
import { useTheme } from '../context/ThemeContext'

export default function Login() {
  const navigate = useNavigate()
  const location = useLocation()
  const { user, loading: authLoading, login } = useAuth()
  const { theme, toggleTheme } = useTheme()
  const [form, setForm] = useState({
    email: location.state?.email || '',
    password: '',
  })
  const [infoMsg] = useState(location.state?.message || '')
  const [error, setError] = useState('')
  const [needsVerification, setNeedsVerification] = useState(false)
  const [loading, setLoading] = useState(false)

  if (!authLoading && user) {
    return <Navigate to="/chat" replace />
  }

  function handleChange(e) {
    setForm({ ...form, [e.target.name]: e.target.value })
  }

  function goToVerifyEmail() {
    const normalizedEmail = form.email.trim().toLowerCase()
    if (typeof window !== 'undefined' && normalizedEmail) {
      try {
        localStorage.setItem('pending_verify_email', normalizedEmail)
      } catch {
        // ignore storage errors
      }
    }
    navigate('/verify-email', { state: { email: normalizedEmail } })
  }

  async function handleSubmit(e) {
    e.preventDefault()
    setError('')
    setNeedsVerification(false)
    setLoading(true)
    try {
      const normalizedEmail = form.email.trim().toLowerCase()
      const res = await api.post('/api/auth/login', {
        email: normalizedEmail,
        password: form.password,
      })
      const token = res.data.access_token
      const meRes = await api.get('/api/auth/me', {
        headers: { Authorization: `Bearer ${token}` },
      })
      login(token, meRes.data)
      navigate('/chat')
    } catch (err) {
      const detail = err.response?.data?.detail || 'Login failed.'
      setError(detail)
      if (
        typeof detail === 'string' &&
        detail.toLowerCase().includes('verify your email')
      ) {
        setNeedsVerification(true)
      }
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="min-h-screen bg-white dark:bg-black text-gray-900 dark:text-zinc-100 flex items-center justify-center p-4 transition-colors">
      <div className="w-full max-w-sm border border-gray-200 dark:border-zinc-800 bg-white dark:bg-zinc-950 p-6">
        <div className="flex items-center justify-between mb-4">
          <h1 className="text-lg font-semibold text-gray-900 dark:text-white">
            Login
          </h1>
          <button
            type="button"
            onClick={toggleTheme}
            className="border border-gray-300 dark:border-zinc-800 px-2 py-0.5 text-xs text-gray-700 dark:text-zinc-300 hover:bg-gray-50 dark:hover:bg-zinc-900"
          >
            {theme === 'dark' ? 'Theme: Dark' : 'Theme: Light'}
          </button>
        </div>

        {infoMsg && (
          <p className="text-green-600 dark:text-green-400 text-sm mb-3">
            {infoMsg}
          </p>
        )}
        {error && (
          <div className="mb-3 space-y-2">
            <p role="alert" className="text-red-600 dark:text-red-400 text-sm">
              {error}
            </p>
            {needsVerification && (
              <button
                type="button"
                onClick={goToVerifyEmail}
                className="w-full border border-blue-600 text-blue-600 dark:text-blue-400 px-3 py-1.5 text-xs font-medium hover:bg-blue-50 dark:hover:bg-blue-950/30"
              >
                Enter 6-digit verification code
              </button>
            )}
          </div>
        )}

        <form onSubmit={handleSubmit} className="flex flex-col gap-3">
          <input
            name="email"
            type="email"
            aria-label="Email address"
            autoComplete="email"
            placeholder="Email"
            value={form.email}
            onChange={handleChange}
            required
            className="border border-gray-300 dark:border-zinc-800 bg-white dark:bg-black text-gray-900 dark:text-white px-3 py-2 text-sm focus:outline-none focus:border-blue-600"
          />
          <input
            name="password"
            type="password"
            aria-label="Password"
            autoComplete="current-password"
            placeholder="Password"
            value={form.password}
            onChange={handleChange}
            required
            className="border border-gray-300 dark:border-zinc-800 bg-white dark:bg-black text-gray-900 dark:text-white px-3 py-2 text-sm focus:outline-none focus:border-blue-600"
          />
          <button
            type="submit"
            disabled={loading}
            className="bg-blue-600 text-white px-4 py-2 text-sm disabled:opacity-50 font-medium"
          >
            {loading ? 'Loading...' : 'Login'}
          </button>
        </form>

        <div className="flex gap-3 mt-4 text-sm flex-wrap">
          <Link to="/register" className="text-blue-600 dark:text-blue-400">
            Register
          </Link>
          <Link
            to="/forgot-password"
            className="text-blue-600 dark:text-blue-400"
          >
            Forgot password
          </Link>
          <Link to="/verify-email" className="text-gray-600 dark:text-zinc-400">
            Verify email
          </Link>
        </div>
      </div>
    </div>
  )
}
