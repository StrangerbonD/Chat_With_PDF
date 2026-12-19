import { useState } from 'react'
import { Link, Navigate, useNavigate } from 'react-router-dom'
import api from '../services/api'
import { useAuth } from '../context/AuthContext'
import { useTheme } from '../context/ThemeContext'
import { validateEmailClient } from '../utils/emailValidation'

export default function Register() {
  const navigate = useNavigate()
  const { user, loading: authLoading } = useAuth()
  const { theme, toggleTheme } = useTheme()
  const [form, setForm] = useState({ full_name: '', email: '', password: '' })
  const [error, setError] = useState('')
  const [awaitingVerifyEmail, setAwaitingVerifyEmail] = useState('')
  const [loading, setLoading] = useState(false)

  if (!authLoading && user) {
    return <Navigate to="/chat" replace />
  }

  function handleChange(e) {
    setForm({ ...form, [e.target.name]: e.target.value })
  }

  async function handleSubmit(e) {
    e.preventDefault()
    setError('')
    setAwaitingVerifyEmail('')

    const check = validateEmailClient(form.email)
    if (!check.valid) {
      setError(check.error)
      return
    }

    setLoading(true)
    const normalizedEmail = check.email
    try {
      const res = await api.post('/api/auth/register', {
        full_name: form.full_name.trim(),
        email: normalizedEmail,
        password: form.password,
      })
      const expiresInMs = (res.data?.expires_in_seconds || 300) * 1000
      const cooldownMs = (res.data?.resend_cooldown_seconds || 60) * 1000
      if (typeof window !== 'undefined') {
        try {
          localStorage.setItem('pending_verify_email', normalizedEmail)
          localStorage.setItem(
            `otp_expires_at_${normalizedEmail}`,
            String(Date.now() + expiresInMs)
          )
          localStorage.setItem(
            `resend_cooldown_${normalizedEmail}`,
            String(Date.now() + cooldownMs)
          )
        } catch {
          // ignore storage errors
        }
      }
      navigate('/verify-email', {
        state: { email: normalizedEmail },
      })
    } catch (err) {
      const msg = err.response?.data?.detail
      const textMsg = typeof msg === 'string' ? msg : 'Registration failed.'
      setError(textMsg)
      if (
        err.response?.status === 429 &&
        textMsg.toLowerCase().includes('verification')
      ) {
        setAwaitingVerifyEmail(normalizedEmail)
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
            Register
          </h1>
          <button
            type="button"
            onClick={toggleTheme}
            className="border border-gray-300 dark:border-zinc-800 px-2 py-0.5 text-xs text-gray-700 dark:text-zinc-300 hover:bg-gray-50 dark:hover:bg-zinc-900"
          >
            {theme === 'dark' ? 'Theme: Dark' : 'Theme: Light'}
          </button>
        </div>

        {error && (
          <div className="mb-3 space-y-2">
            <p role="alert" className="text-red-600 dark:text-red-400 text-sm">
              {error}
            </p>
            {awaitingVerifyEmail && (
              <button
                type="button"
                onClick={() =>
                  navigate('/verify-email', {
                    state: { email: awaitingVerifyEmail },
                  })
                }
                className="w-full border border-blue-600 text-blue-600 dark:text-blue-400 px-3 py-1.5 text-xs font-medium hover:bg-blue-50 dark:hover:bg-blue-950/30"
              >
                Go to Verify Email
              </button>
            )}
          </div>
        )}

        <form onSubmit={handleSubmit} className="flex flex-col gap-3">
          <input
            name="full_name"
            type="text"
            aria-label="Full name"
            autoComplete="name"
            maxLength={120}
            placeholder="Full name"
            value={form.full_name}
            onChange={handleChange}
            required
            className="border border-gray-300 dark:border-zinc-800 bg-white dark:bg-black text-gray-900 dark:text-white px-3 py-2 text-sm focus:outline-none focus:border-blue-600"
          />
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
            autoComplete="new-password"
            placeholder="Password (min 8 chars, letter + number)"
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
            {loading ? 'Loading...' : 'Register'}
          </button>
        </form>
        <div className="flex gap-3 mt-4 text-sm">
          <Link to="/login" className="text-blue-600 dark:text-blue-400">
            Login
          </Link>
        </div>
      </div>
    </div>
  )
}
