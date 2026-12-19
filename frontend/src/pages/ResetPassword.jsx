import { useEffect, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import api from '../services/api'
import { useTheme } from '../context/ThemeContext'

function formatTimer(seconds) {
  if (seconds <= 0) return '0:00'
  const m = Math.floor(seconds / 60)
  const s = seconds % 60
  return `${m}:${s < 10 ? '0' : ''}${s}`
}

export default function ResetPassword() {
  const navigate = useNavigate()
  const location = useLocation()
  const { theme, toggleTheme } = useTheme()
  const [form, setForm] = useState(() => {
    let savedEmail = location.state?.email || ''
    if (!savedEmail && typeof window !== 'undefined') {
      try {
        savedEmail = localStorage.getItem('pending_reset_email') || ''
      } catch {
        savedEmail = ''
      }
    }
    return {
      email: savedEmail,
      code: '',
      new_password: '',
    }
  })
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [timeLeft, setTimeLeft] = useState(null)

  useEffect(() => {
    if (!form.email.trim() || typeof window === 'undefined') {
      setTimeLeft(null)
      return
    }
    const normalized = form.email.trim().toLowerCase()
    try {
      const stored = parseInt(
        localStorage.getItem(`reset_expires_at_${normalized}`) || '',
        10
      )
      if (!Number.isNaN(stored) && stored > 0) {
        setTimeLeft(Math.max(0, Math.ceil((stored - Date.now()) / 1000)))
      } else {
        setTimeLeft(null)
      }
    } catch {
      setTimeLeft(null)
    }
  }, [form.email])

  useEffect(() => {
    if (timeLeft === null || timeLeft <= 0) return
    const timer = setInterval(() => {
      setTimeLeft((prev) => (prev === null || prev <= 1 ? 0 : prev - 1))
    }, 1000)
    return () => clearInterval(timer)
  }, [timeLeft])

  function handleChange(e) {
    const { name, value } = e.target
    if (name === 'code') {
      setForm({ ...form, code: value.replace(/\D/g, '').slice(0, 6) })
      return
    }
    setForm({ ...form, [name]: value })
  }

  async function handleSubmit(e) {
    e.preventDefault()
    setError('')
    const normalizedEmail = form.email.trim().toLowerCase()

    if (!/^\d{6}$/.test(form.code.trim())) {
      setError('Please enter the 6-digit reset code sent to your email.')
      return
    }

    setLoading(true)
    try {
      await api.post('/api/auth/reset-password', {
        email: normalizedEmail,
        code: form.code.trim(),
        new_password: form.new_password,
      })
      if (typeof window !== 'undefined') {
        try {
          localStorage.removeItem('pending_reset_email')
          localStorage.removeItem(`reset_expires_at_${normalizedEmail}`)
        } catch {
          // ignore
        }
      }
      navigate('/login', {
        state: {
          email: normalizedEmail,
          message:
            'Password reset successful. Please log in with your new password.',
        },
      })
    } catch (err) {
      setError(err.response?.data?.detail || 'Reset failed.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="min-h-screen bg-white dark:bg-black text-gray-900 dark:text-zinc-100 flex items-center justify-center p-4 transition-colors">
      <div className="w-full max-w-sm border border-gray-200 dark:border-zinc-800 bg-white dark:bg-zinc-950 p-6">
        <div className="flex items-center justify-between mb-4">
          <h1 className="text-lg font-semibold text-gray-900 dark:text-white">
            Reset Password
          </h1>
          <button
            type="button"
            onClick={toggleTheme}
            className="border border-gray-300 dark:border-zinc-800 px-2 py-0.5 text-xs text-gray-700 dark:text-zinc-300 hover:bg-gray-50 dark:hover:bg-zinc-900"
          >
            {theme === 'dark' ? 'Theme: Dark' : 'Theme: Light'}
          </button>
        </div>

        {timeLeft !== null && (
          <p
            className={`text-xs mb-3 font-medium ${
              timeLeft > 0
                ? 'text-blue-600 dark:text-blue-400'
                : 'text-red-600 dark:text-red-400'
            }`}
          >
            {timeLeft > 0
              ? `Reset code valid for: ${formatTimer(timeLeft)}`
              : 'Code expired (5 minutes passed). Request a new code if needed.'}
          </p>
        )}

        {error && (
          <p role="alert" className="text-red-600 dark:text-red-400 text-sm mb-3">
            {error}
          </p>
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
            name="code"
            type="text"
            inputMode="numeric"
            aria-label="6-digit reset code"
            autoComplete="one-time-code"
            placeholder="Enter 6-digit code from email"
            value={form.code}
            onChange={handleChange}
            maxLength={6}
            required
            className="border border-gray-300 dark:border-zinc-800 bg-white dark:bg-black text-gray-900 dark:text-white px-3 py-2 text-sm tracking-widest font-mono focus:outline-none focus:border-blue-600"
          />
          <input
            name="new_password"
            type="password"
            aria-label="New password"
            autoComplete="new-password"
            placeholder="New password (min 8 chars, letter + number)"
            value={form.new_password}
            onChange={handleChange}
            required
            className="border border-gray-300 dark:border-zinc-800 bg-white dark:bg-black text-gray-900 dark:text-white px-3 py-2 text-sm focus:outline-none focus:border-blue-600"
          />
          <button
            type="submit"
            disabled={loading}
            className="bg-blue-600 text-white px-4 py-2 text-sm disabled:opacity-50 font-medium"
          >
            {loading ? 'Resetting...' : 'Reset Password'}
          </button>
        </form>

        <div className="flex gap-3 mt-4 text-sm">
          <Link
            to="/forgot-password"
            className="text-blue-600 dark:text-blue-400"
          >
            Request new code
          </Link>
          <Link to="/login" className="text-blue-600 dark:text-blue-400">
            Login
          </Link>
        </div>
      </div>
    </div>
  )
}
