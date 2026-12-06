import api from './api';

export const authService = {
  async ensureCsrf() {
    try {
      await api.get('/auth/csrf/');
    } catch {
      // Ignore if endpoint is temporarily unavailable
    }
  },

  async register(userData) {
    await this.ensureCsrf();
    const response = await api.post('/auth/register/', userData);
    return response.data;
  },

  async verifyEmail({ challenge_id, email, otp }) {
    await this.ensureCsrf();
    const response = await api.post('/auth/verify-email/', { challenge_id, email, otp });
    if (response.data?.user) {
      localStorage.setItem('user', JSON.stringify(response.data.user));
    }
    return response.data;
  },

  async resendOtp({ challenge_id, email }) {
    await this.ensureCsrf();
    const response = await api.post('/auth/resend-otp/', { challenge_id, email });
    return response.data;
  },

  async login(username, password) {
    await this.ensureCsrf();
    const response = await api.post('/auth/login/', { username, password });
    // For admin MFA, do NOT persist user session until OTP is verified
    if (!response.data?.mfa_required && response.data?.user) {
      localStorage.setItem('user', JSON.stringify(response.data.user));
    }
    return response.data;
  },

  async verifyAdminLoginOtp({ challenge_id, otp }) {
    await this.ensureCsrf();
    const response = await api.post('/auth/admin/verify-login-otp/', { challenge_id, otp });
    if (response.data?.user) {
      localStorage.setItem('user', JSON.stringify(response.data.user));
    }
    return response.data;
  },

  async resendAdminLoginOtp({ challenge_id }) {
    await this.ensureCsrf();
    const response = await api.post('/auth/admin/resend-login-otp/', { challenge_id });
    return response.data;
  },

  async logout() {
    try {
      await this.ensureCsrf();
      await api.post('/auth/logout/', {});
    } catch {
      // Clear local user state even if server session already expired
    } finally {
      localStorage.removeItem('user');
      sessionStorage.removeItem('morpheus_admin_mfa_session');
    }
  },

  async getProfile() {
    const response = await api.get('/auth/me/');
    if (response.data) {
      localStorage.setItem('user', JSON.stringify(response.data));
    }
    return response.data;
  },

  async updateProfile(profileData) {
    const response = await api.patch('/auth/me/', profileData);
    if (response.data && response.data.user) {
      localStorage.setItem('user', JSON.stringify(response.data.user));
    }
    return response.data;
  },

  async changePassword(oldPassword, newPassword) {
    const response = await api.post('/auth/change-password/', {
      old_password: oldPassword,
      new_password: newPassword,
    });
    localStorage.removeItem('user');
    return response.data;
  },

  async requestPasswordReset(email) {
    await this.ensureCsrf();
    const response = await api.post('/auth/forgot-password/', {
      email: (email || '').trim().toLowerCase(),
    });
    return response.data;
  },

  async verifyPasswordResetOtp({ email, otp }) {
    await this.ensureCsrf();
    const response = await api.post('/auth/reset-password/verify-otp/', {
      email: (email || '').trim().toLowerCase(),
      otp: (otp || '').trim(),
    });
    return response.data;
  },

  async resendPasswordResetOtp({ email }) {
    await this.ensureCsrf();
    const response = await api.post('/auth/reset-password/resend-otp/', {
      email: (email || '').trim().toLowerCase(),
    });
    return response.data;
  },

  async resetPassword({ reset_token, email, new_password, new_password_confirm }) {
    await this.ensureCsrf();
    const response = await api.post('/auth/reset-password/', {
      reset_token,
      email: (email || '').trim().toLowerCase(),
      new_password,
      new_password_confirm,
    });
    localStorage.removeItem('user');
    return response.data;
  },
};
