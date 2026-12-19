import axios from 'axios'

let accessToken = null
let activeRefreshPromise = null
const tokenListeners = new Set()

export function setAccessToken(token) {
  accessToken = token || null
  tokenListeners.forEach((fn) => {
    try {
      fn(accessToken)
    } catch {
      // ignore listener errors
    }
  })
}

export function getAccessToken() {
  return accessToken
}

export function subscribeAccessToken(listener) {
  tokenListeners.add(listener)
  return () => tokenListeners.delete(listener)
}

export function clearClientAuthStorage() {
  if (typeof window === 'undefined') return
  try {
    const keysToRemove = []
    for (let i = 0; i < localStorage.length; i += 1) {
      const k = localStorage.key(i)
      if (
        k &&
        (k.startsWith('chat_history_') ||
          k.startsWith('pending_verify_') ||
          k.startsWith('pending_reset_') ||
          k.startsWith('otp_expires_at_') ||
          k.startsWith('resend_cooldown_') ||
          k.startsWith('reset_expires_at_'))
      ) {
        keysToRemove.push(k)
      }
    }
    keysToRemove.forEach((k) => localStorage.removeItem(k))
  } catch {
    // ignore storage access errors
  }
}

const envApiUrl = import.meta.env.VITE_API_URL
const rawBaseURL =
  envApiUrl !== undefined
    ? String(envApiUrl)
    : import.meta.env.PROD
    ? ''
    : 'http://localhost:8000'
const baseURL = rawBaseURL.trim().replace(/\/+$/, '')

const directUploadBaseURL = String(import.meta.env.VITE_DIRECT_API_URL || '')
  .trim()
  .replace(/\/+$/, '')

const api = axios.create({
  baseURL,
  withCredentials: true,
})

function normalizeValidationErrors(error) {
  if (error.response?.data?.detail) {
    const detail = error.response.data.detail
    if (Array.isArray(detail)) {
      error.response.data.detail = detail
        .map((item) =>
          item.msg
            ? item.msg.replace(/^Value error,\s*/i, '')
            : typeof item === 'string'
            ? item
            : JSON.stringify(item)
        )
        .join('. ')
    } else if (typeof detail === 'object') {
      error.response.data.detail = detail.msg || JSON.stringify(detail)
    }
  }
}

/**
 * Shared singleton refresh request used by BOTH AuthContext startup (React StrictMode safe)
 * and the 401 response interceptor so concurrent calls never race the same refresh cookie.
 */
export async function refreshAccessToken() {
  if (activeRefreshPromise) {
    return activeRefreshPromise
  }

  activeRefreshPromise = api
    .post('/api/auth/refresh')
    .then((response) => {
      const newToken = response.data.access_token
      setAccessToken(newToken)
      return newToken
    })
    .finally(() => {
      activeRefreshPromise = null
    })

  return activeRefreshPromise
}

/**
 * Upload a PDF FormData payload. When VITE_DIRECT_API_URL is configured (e.g. Render URL
 * alongside a Vercel `/api/*` rewrite), uploads go directly to Render with the Bearer token
 * to bypass Vercel Free's 4.5 MB proxy body limit while keeping auth cookies first-party.
 */
export async function uploadPdfRequest(formData) {
  if (directUploadBaseURL) {
    try {
      return await axios.post(
        `${directUploadBaseURL}/api/documents/upload`,
        formData,
        {
          withCredentials: false,
          headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {},
        }
      )
    } catch (err) {
      normalizeValidationErrors(err)
      if (err.response?.status === 401) {
        const freshToken = await refreshAccessToken()
        return axios.post(
          `${directUploadBaseURL}/api/documents/upload`,
          formData,
          {
            withCredentials: false,
            headers: { Authorization: `Bearer ${freshToken}` },
          }
        )
      }
      throw err
    }
  }
  return api.post('/api/documents/upload', formData)
}

api.interceptors.request.use((config) => {
  if (accessToken && !config.headers['Authorization']) {
    config.headers['Authorization'] = `Bearer ${accessToken}`
  }
  return config
})

api.interceptors.response.use(
  (response) => response,
  async (error) => {
    normalizeValidationErrors(error)

    const originalRequest = error.config
    if (!originalRequest) {
      return Promise.reject(error)
    }

    if (error.response?.status === 401 && !originalRequest._retry) {
      if (
        originalRequest.url?.includes('/api/auth/login') ||
        originalRequest.url?.includes('/api/auth/refresh') ||
        originalRequest.url?.includes('/api/auth/register')
      ) {
        return Promise.reject(error)
      }

      originalRequest._retry = true
      try {
        const newToken = await refreshAccessToken()
        originalRequest.headers['Authorization'] = `Bearer ${newToken}`
        return api(originalRequest)
      } catch (refreshError) {
        window.dispatchEvent(new Event('auth:logout'))
        return Promise.reject(refreshError)
      }
    }

    return Promise.reject(error)
  }
)

export default api
