import axios from 'axios';

const API_BASE_URL = import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000/api/v1';

export function getCookie(name) {
  if (typeof document === 'undefined' || !document.cookie) return null;
  const cookies = document.cookie.split(';');
  for (let i = 0; i < cookies.length; i += 1) {
    const cookie = cookies[i].trim();
    if (cookie.startsWith(`${name}=`)) {
      return decodeURIComponent(cookie.substring(name.length + 1));
    }
  }
  return null;
}

const api = axios.create({
  baseURL: API_BASE_URL,
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
    'X-Auth-Transport': 'cookie',
  },
});

// Request interceptor: attach CSRF token on state-changing requests
api.interceptors.request.use(
  (config) => {
    const method = (config.method || 'get').toLowerCase();
    if (!['get', 'head', 'options', 'trace'].includes(method)) {
      const csrfToken = getCookie('csrftoken');
      if (csrfToken) {
        config.headers['X-CSRFToken'] = csrfToken;
      }
    }
    config.headers['X-Auth-Transport'] = 'cookie';
    return config;
  },
  (error) => Promise.reject(error)
);

let refreshPromise = null;

// Response interceptor: transparent single-flight HttpOnly cookie refresh on 401
api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config;
    const url = originalRequest?.url || '';
    if (
      error.response &&
      error.response.status === 401 &&
      originalRequest &&
      !originalRequest._retry &&
      !url.includes('/auth/login/') &&
      !url.includes('/auth/refresh/') &&
      !url.includes('/auth/admin/verify-login-otp/') &&
      !url.includes('/auth/forgot-password/') &&
      !url.includes('/auth/reset-password/') &&
      !url.includes('/auth/logout/')
    ) {
      originalRequest._retry = true;
      try {
        if (!refreshPromise) {
          const csrfToken = getCookie('csrftoken');
          refreshPromise = axios.post(
            `${API_BASE_URL}/auth/refresh/`,
            {},
            {
              withCredentials: true,
              headers: {
                'Content-Type': 'application/json',
                'X-Auth-Transport': 'cookie',
                ...(csrfToken ? { 'X-CSRFToken': csrfToken } : {}),
              },
            }
          ).finally(() => {
            refreshPromise = null;
          });
        }
        await refreshPromise;
        return api(originalRequest);
      } catch (refreshErr) {
        localStorage.removeItem('user');
        const publicPaths = ['/', '/login', '/register', '/verify-email', '/admin-mfa', '/forgot-password'];
        if (typeof window !== 'undefined' && !publicPaths.includes(window.location.pathname)) {
          window.location.href = '/login?expired=1';
        }
        return Promise.reject(refreshErr);
      }
    }
    return Promise.reject(error);
  }
);

export default api;
