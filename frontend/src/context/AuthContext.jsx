import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import api, {
  clearClientAuthStorage,
  getAccessToken,
  refreshAccessToken,
  setAccessToken,
  subscribeAccessToken,
} from '../services/api'

const AuthContext = createContext(null)

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null)
  const [token, setToken] = useState(() => getAccessToken())
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    return subscribeAccessToken((updated) => {
      setToken(updated)
    })
  }, [])

  useEffect(() => {
    let cancelled = false

    async function init() {
      try {
        await refreshAccessToken()
        const meRes = await api.get('/api/auth/me')
        if (!cancelled) {
          setUser(meRes.data)
        }
      } catch {
        if (!cancelled) {
          setAccessToken(null)
          setUser(null)
        }
      } finally {
        if (!cancelled) {
          setLoading(false)
        }
      }
    }

    init()
    return () => {
      cancelled = true
    }
  }, [])

  const logout = useCallback(async () => {
    try {
      await api.post('/api/auth/logout')
    } catch {
      // ignore network/logout errors
    }
    clearClientAuthStorage()
    setAccessToken(null)
    setUser(null)
  }, [])

  useEffect(() => {
    function handleAuthLogout() {
      clearClientAuthStorage()
      setAccessToken(null)
      setUser(null)
    }
    window.addEventListener('auth:logout', handleAuthLogout)
    return () => window.removeEventListener('auth:logout', handleAuthLogout)
  }, [])

  const login = useCallback((newToken, userData) => {
    setAccessToken(newToken)
    setUser(userData)
  }, [])

  return (
    <AuthContext.Provider
      value={{ user, accessToken: token, loading, login, logout }}
    >
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth() {
  return useContext(AuthContext)
}
