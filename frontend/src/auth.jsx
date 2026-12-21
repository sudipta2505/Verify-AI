import { createContext, useContext, useEffect, useState } from 'react'
import { api } from './api'

const Ctx = createContext(null)
export const useAuth = () => useContext(Ctx)

export function AuthProvider({ children }) {
  const [user, setUser] = useState(undefined) // undefined = still checking
  useEffect(() => { api('/me').then(setUser).catch(() => setUser(null)) }, [])
  const value = {
    user, setUser,
    login: async b => setUser(await api('/login', 'POST', b)),
    signup: async b => setUser(await api('/signup', 'POST', b)),
    logout: async () => { await api('/logout', 'POST'); setUser(null) },
  }
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}
