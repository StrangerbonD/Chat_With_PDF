import { useEffect, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import api from '../services/api'
import { useTheme } from '../context/ThemeContext'

function formatTimer(seconds) {
  if (seconds <= 0) return '0:00'
  const m = Math.floor(seconds / 60)
  const s = seconds % 60
  return `${m}:${s < 10 ? '0' : ''}${s}`
}

export default function VerifyEmail() {
  const navigate = useNavigate()
  const location = useLocation()
  const { theme, toggleTheme } = useTheme()

  const [email, setEmail] = useState(() => {
    if (location.state?.email) return location.state.email
    if (typeof window !== 'undefined') {
      try {
        return localStorage.getItem('pending_verify_email') || ''
      } catch {
        return ''
      }
    }
    return ''
  })

  const [code, setCode] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const [resending, setResending] = useState(false)
  const [resendMsg, setResendMsg] = useState('')
  const [timeLeft, setTimeLeft] = useState(null)
  const [cooldown, setCooldown] = useState(0)

  // Load persisted 5-minute OTP expiry and 60s resend cooldown for this email
  useEffect(() => {
    if (!email.trim() || typeof window === 'undefined') {
      setTimeLeft(null)
      setCooldown(0)
      return
    }
    const normalized = email.trim().toLowerCase()
    const expiryKey = `otp_expires_at_${normalized}`
    const cooldownKey = `resend_cooldown_${normalized}`

    try {
      const storedExpiry = parseInt(localStorage.getItem(expiryKey) || '', 10)
      if (!Number.isNaN(storedExpiry) && storedExpiry > 0) {
        setTimeLeft(Math.max(0, Math.ceil((storedExpiry - Date.now()) / 1000)))
      } else {
        setTimeLeft(null)
      }

      const storedCd = parseInt(localStorage.getItem(cooldownKey) || '', 10)
      if (!Number.isNaN(storedCd) && storedCd > Date.now()) {
        setCooldown(Math.max(0, Math.ceil((storedCd - Date.now()) / 1000)))
      } else {
        setCooldown(0)
      }
    } catch {
      setTimeLeft(null)
      setCooldown(0)
    }
  }, [email])

  // 5-minute OTP expiry countdown
  useEffect(() => {
    if (timeLeft === null || timeLeft <= 0) return
    const timer = setInterval(() => {
      setTimeLeft((prev) => (prev === null || prev <= 1 ? 0 : prev - 1))
    }, 1000)
    return () => clearInterval(timer)
  }, [timeLeft])

  // 60-second resend cooldown timer
  useEffect(() => {
    if (cooldown <= 0) return
    const timer = setInterval(() => {
      setCooldown((prev) => (prev <= 1 ? 0 : prev - 1))
    }, 1000)
    return () => clearInterval(timer)
  }, [cooldown])

  async function handleSubmit(e) {
    e.preventDefault()
    setError('')
    const normalizedEmail = email.trim().toLowerCase()
    const trimmedCode = code.trim()

    if (!/^\d{6}$/.test(trimmedCode)) {
      setError('Please enter the 6-digit verification code sent to your email.')
      return
    }

    if (timeLeft === 0) {
      setError('Verification code has expired. Please click Resend code.')
      return
    }

    setLoading(true)
    try {
      await api.post('/api/auth/verify-email', {
        email: normalizedEmail,
        code: trimmedCode,
      })
      if (typeof window !== 'undefined') {
        try {
          localStorage.removeItem('pending_verify_email')
          localStorage.removeItem(`otp_expires_at_${normalizedEmail}`)
          localStorage.removeItem(`resend_cooldown_${normalizedEmail}`)
        } catch {
          // ignore
        }
      }
      navigate('/login', {
        state: {
          email: normalizedEmail,
          message: 'Email verified successfully. You can now log in.',
        },
      })
    } catch (err) {
      setError(
        err.response?.data?.detail ||
          'Verification failed. Please check the code.'
      )
    } finally {
      setLoading(false)
    }
  }

  async function handleResend() {
    if (cooldown > 0 || resending) return
    const normalizedEmail = email.trim().toLowerCase()
    if (!normalizedEmail) {
      setError('Please enter your email address.')
      return
    }

    setError('')
    setResendMsg('')
    setResending(true)
    try {
      const res = await api.post('/api/auth/resend-code', {
        email: normalizedEmail,
        purpose: 'verify_email',
      })
      const expiresInSec = res.data?.expires_in_seconds || 300
      const cooldownSec = res.data?.resend_cooldown_seconds || 60
      if (typeof window !== 'undefined') {
        try {
          localStorage.setItem('pending_verify_email', normalizedEmail)
          localStorage.setItem(
            `otp_expires_at_${normalizedEmail}`,
            String(Date.now() + expiresInSec * 1000)
          )
          localStorage.setItem(
            `resend_cooldown_${normalizedEmail}`,
            String(Date.now() + cooldownSec * 1000)
          )
        } catch {
          // ignore
        }
      }
      setTimeLeft(expiresInSec)
      setCooldown(cooldownSec)
      setCode('')
      setResendMsg(
        res.data?.message || 'A new 6-digit code has been sent to your email.'
      )
    } catch (err) {
      setError(err.response?.data?.detail || 'Resend failed.')
    } finally {
      setResending(false)
    }
  }

  return (
    <div className="min-h-screen bg-white dark:bg-black text-gray-900 dark:text-zinc-100 flex items-center justify-center p-4 transition-colors">
      <div className="w-full max-w-sm border border-gray-200 dark:border-zinc-800 bg-white dark:bg-zinc-950 p-6">
        <div className="flex items-center justify-between mb-4">
          <h1 className="text-lg font-semibold text-gray-900 dark:text-white">
            Verify Email
          </h1>
          <button
            type="button"
            onClick={toggleTheme}
            className="border border-gray-300 dark:border-zinc-800 px-2 py-0.5 text-xs text-gray-700 dark:text-zinc-300 hover:bg-gray-50 dark:hover:bg-zinc-900"
          >
            {theme === 'dark' ? 'Theme: Dark' : 'Theme: Light'}
          </button>
        </div>

        <div className="border border-gray-200 dark:border-zinc-800 bg-gray-50 dark:bg-black p-3 mb-4 text-xs text-gray-700 dark:text-zinc-300">
          <p>
            Enter the 6-digit verification code sent to{' '}
            <span className="font-semibold text-gray-900 dark:text-white">
              {email || 'your email'}
            </span>
            .
          </p>
          {timeLeft !== null && (
            <p
              className={`mt-1 font-medium ${
                timeLeft > 0
                  ? 'text-blue-600 dark:text-blue-400'
                  : 'text-red-600 dark:text-red-400'
              }`}
            >
              {timeLeft > 0
                ? `Code valid for: ${formatTimer(timeLeft)}`
                : 'Code expired (5 minutes passed). Click Resend code below.'}
            </p>
          )}
        </div>

        {error && (
          <p role="alert" className="text-red-600 dark:text-red-400 text-sm mb-3">
            {error}
          </p>
        )}
        {resendMsg && (
          <p className="text-green-600 dark:text-green-400 text-sm mb-3">
            {resendMsg}
          </p>
        )}

        <form onSubmit={handleSubmit} className="flex flex-col gap-3">
          <input
            type="email"
            aria-label="Email address"
            placeholder="Email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
            className="border border-gray-300 dark:border-zinc-800 bg-white dark:bg-black text-gray-900 dark:text-white px-3 py-2 text-sm focus:outline-none focus:border-blue-600"
          />
          <input
            type="text"
            inputMode="numeric"
            aria-label="6-digit verification code"
            autoComplete="one-time-code"
            placeholder="Enter 6-digit code from email"
            value={code}
            onChange={(e) =>
              setCode(e.target.value.replace(/\D/g, '').slice(0, 6))
            }
            maxLength={6}
            required
            className="border border-gray-300 dark:border-zinc-800 bg-white dark:bg-black text-gray-900 dark:text-white px-3 py-2 text-sm tracking-widest font-mono focus:outline-none focus:border-blue-600"
          />
          <button
            type="submit"
            disabled={loading || timeLeft === 0}
            className="bg-blue-600 text-white px-4 py-2 text-sm disabled:opacity-50 font-medium"
          >
            {loading ? 'Verifying...' : 'Verify Email'}
          </button>
        </form>

        <div className="flex items-center justify-between mt-4 text-sm">
          <button
            type="button"
            onClick={handleResend}
            disabled={cooldown > 0 || resending}
            className="text-blue-600 dark:text-blue-400 disabled:opacity-50 text-xs"
          >
            {cooldown > 0
              ? `Resend code (${formatTimer(cooldown)})`
              : resending
              ? 'Sending...'
              : timeLeft === null
              ? 'Send code'
              : 'Resend code'}
          </button>
          <button
            type="button"
            onClick={() => navigate('/login')}
            className="text-gray-600 dark:text-zinc-400 text-xs hover:underline"
          >
            Back to Login
          </button>
        </div>
      </div>
    </div>
  )
}
