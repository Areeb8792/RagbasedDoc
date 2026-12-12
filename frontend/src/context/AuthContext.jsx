import React, { createContext, useContext, useState, useEffect } from 'react';
import { authService } from '../services/authService';

const AuthContext = createContext();

export const AuthProvider = ({ children }) => {
  const [user, setUser] = useState(() => {
    try {
      const saved = localStorage.getItem('user');
      return saved ? JSON.parse(saved) : null;
    } catch {
      return null;
    }
  });
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const initAuth = async () => {
      await authService.ensureCsrf();
      try {
        const profile = await authService.getProfile();
        setUser(profile);
      } catch {
        localStorage.removeItem('user');
        setUser(null);
      } finally {
        setLoading(false);
      }
    };

    initAuth();
  }, []);

  const login = async (username, password) => {
    const data = await authService.login(username, password);
    if (!data?.mfa_required && data?.user) {
      setUser(data.user);
    }
    return data;
  };

  const verifyAdminLoginOtp = async (challengeData) => {
    const data = await authService.verifyAdminLoginOtp(challengeData);
    if (data?.user) {
      setUser(data.user);
    }
    return data;
  };

  const register = async (userData) => {
    return authService.register(userData);
  };

  const verifyEmail = async (challengeData) => {
    const data = await authService.verifyEmail(challengeData);
    if (data?.user) {
      setUser(data.user);
    }
    return data;
  };

  const logout = async () => {
    await authService.logout();
    setUser(null);
  };

  const updateUser = (updatedData) => {
    setUser((prev) => ({ ...prev, ...updatedData }));
  };

  const isAdmin = Boolean(user && (user.role === 'admin' || user.role === 'superadmin'));
  const isStudent = Boolean(user && user.role === 'student');

  return (
    <AuthContext.Provider
      value={{
        user,
        loading,
        login,
        verifyAdminLoginOtp,
        register,
        verifyEmail,
        logout,
        updateUser,
        isAdmin,
        isStudent,
        isAuthenticated: !!user,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = () => useContext(AuthContext);
