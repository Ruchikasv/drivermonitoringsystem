import React, { createContext, useContext, useState, useEffect, useCallback } from 'react';
import { authService } from '../services/authService';

const AuthContext = createContext(null);

export const AuthProvider = ({ children }) => {
  const [owner, setOwner] = useState(() => authService.getCachedProfile());
  const [loading, setLoading] = useState(true);

  const verifyAuth = useCallback(async () => {
    try {
      const profile = await authService.getProfile();
      setOwner(profile);
      return profile;
    } catch (err) {
      setOwner(null);
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    verifyAuth();
  }, [verifyAuth]);

  // Keep owner state synchronized when switching accounts across tabs
  useEffect(() => {
    const handleStorageChange = (e) => {
      if (e.key === 'dms_owner_token' || e.key === 'dms_owner_profile') {
        const cached = authService.getCachedProfile();
        setOwner(cached);
        if (e.newValue) {
          verifyAuth();
        } else {
          setOwner(null);
        }
      }
    };
    window.addEventListener('storage', handleStorageChange);
    return () => window.removeEventListener('storage', handleStorageChange);
  }, [verifyAuth]);

  const login = async (email, password) => {
    setOwner(null);
    const res = await authService.login(email, password);
    const profile = { owner_id: res.owner_id, name: res.name, email: res.email };
    setOwner(profile);
    return res;
  };

  const register = async (name, email, password) => {
    setOwner(null);
    const res = await authService.register(name, email, password);
    const profile = { owner_id: res.owner_id, name: res.name, email: res.email };
    setOwner(profile);
    return res;
  };

  const logout = async () => {
    await authService.logout();
    setOwner(null);
  };

  return (
    <AuthContext.Provider value={{ owner, loading, login, register, logout, verifyAuth, isAuthenticated: Boolean(owner) }}>
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
};
