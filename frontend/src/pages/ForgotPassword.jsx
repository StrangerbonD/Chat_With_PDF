import { useState } from 'react'
import { Link } from 'react-router-dom'
import api from '../services/api'
import { useTheme } from '../context/ThemeContext'
import { validateEmailClient } from '../utils/emailValidation'

export default function ForgotPassword() {
  const { theme, toggleTheme } = useTheme()
  const [email, setEmail] = useState('')
  const [error, setError] = useState('')
  const [success, setSuccess] = useState(false)
  const [loading, setLoading] = useState(false)

  async function handleSubmit(e) {
    e.preventDefault()
    setError('')

    const check = validateEmailClient(email)
    if (!check.valid) {
      setError(check.error)
      return
    }

    setLoading(true)
    try {
      const normalizedEmail = check.email
      const res = await api.post('/api/auth/forgot-password', {
        email: normalizedEmail,
      })
      const expiresInMs = (res.data?.expires_in_seconds || 300) * 1000
      if (typeof window !== 'undefined') {
        try {
          localStorage.setItem('pending_reset_email', normalizedEmail)
          localStorage.setItem(
            `reset_expires_at_${normalizedEmail}`,
            String(Date.now() + expiresInMs)
          )
        } catch {
          // ignore
        }
      }
      setEmail(normalizedEmail)
      setSuccess(true)
    } catch (err) {
      setError(err.response?.data?.detail || 'Request failed.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="min-h-screen bg-white dark:bg-black text-gray-900 dark:text-zinc-100 flex items-center justify-center p-4 transition-colors">
      <div className="w-full max-w-sm border border-gray-200 dark:border-zinc-800 bg-white dark:bg-zinc-950 p-6">
        <div className="flex items-center justify-between mb-4">
          <h1 className="text-lg font-semibold text-gray-900 dark:text-white">
            Forgot Password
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
          <p role="alert" className="text-red-600 dark:text-red-400 text-sm mb-3">
            {error}
          </p>
        )}
        {success ? (
          <div className="flex flex-col gap-3">
            <p className="text-green-600 dark:text-green-400 text-sm">
              If an account exists for {email}, a 6-digit reset code has been sent to your email. It is valid for 5 minutes.
            </p>
            <Link
              to="/reset-password"
              state={{ email }}
              className="bg-blue-600 text-white px-4 py-2 text-sm text-center font-medium"
            >
              Continue to Reset Password
            </Link>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="flex flex-col gap-3">
            <input
              type="email"
              aria-label="Email address"
              autoComplete="email"
              placeholder="Email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              required
              className="border border-gray-300 dark:border-zinc-800 bg-white dark:bg-black text-gray-900 dark:text-white px-3 py-2 text-sm focus:outline-none focus:border-blue-600"
            />
            <button
              type="submit"
              disabled={loading}
              className="bg-blue-600 text-white px-4 py-2 text-sm disabled:opacity-50 font-medium"
            >
              {loading ? 'Sending...' : 'Send 6-digit code'}
            </button>
          </form>
        )}
        <div className="flex gap-3 mt-4 text-sm">
          <Link to="/reset-password" className="text-blue-600 dark:text-blue-400">
            Reset password
          </Link>
          <Link to="/login" className="text-blue-600 dark:text-blue-400">
            Login
          </Link>
        </div>
      </div>
    </div>
  )
}
