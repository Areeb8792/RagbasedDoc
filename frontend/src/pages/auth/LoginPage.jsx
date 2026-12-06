import React, { useState } from 'react';
import { Link, useNavigate, useLocation } from 'react-router-dom';
import { useAuth } from '../../context/AuthContext';
import { ThemeToggle } from '../../components/common/ThemeToggle';
import { AmbientBackground } from '../../components/common/AmbientBackground';
import { Eye, EyeOff, Loader2, ArrowRight } from 'lucide-react';
import toast from 'react-hot-toast';

export const LoginPage = () => {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);

  const { login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!username.trim() || !password) {
      toast.error('Please enter both username and password.');
      return;
    }

    setLoading(true);
    try {
      const data = await login(username.trim(), password);

      if (data?.mfa_required) {
        toast.success('Verification code dispatched to the administrator inbox.');
        navigate('/admin-mfa', {
          state: {
            challengeId: data.challenge_id,
            maskedEmail: data.masked_email,
            resendCooldown: data.resend_cooldown || 60,
            expiresIn: data.expires_in || 300,
          },
        });
        return;
      }

      toast.success(`Welcome back, ${data.user.first_name || data.user.username}!`);

      if (data.user.role === 'admin' || data.user.role === 'superadmin') {
        navigate('/admin');
      } else {
        const destination = location.state?.from?.pathname;
        navigate(destination && destination !== '/student' && destination !== '/student/' ? destination : '/student/chat');
      }
    } catch (err) {
      const details = err.response?.data?.error?.details || {};
      const rawCode = details?.code;
      const errCode = Array.isArray(rawCode) ? rawCode[0] : rawCode;
      const rawDetail = details?.detail;
      const detailMsg = Array.isArray(rawDetail) ? rawDetail[0] : rawDetail;

      if (errCode === 'EMAIL_NOT_VERIFIED') {
        const rawChallengeId = Array.isArray(details.challenge_id) ? details.challenge_id[0] : details.challenge_id;
        const rawEmail = Array.isArray(details.email) ? details.email[0] : details.email;
        const rawMasked = Array.isArray(details.masked_email) ? details.masked_email[0] : details.masked_email;
        toast.error(detailMsg || 'Please verify your email before logging in.');
        navigate('/verify-email', {
          state: {
            challengeId: rawChallengeId,
            email: rawEmail,
            maskedEmail: rawMasked,
            resendCooldown: 60,
          },
        });
        return;
      }

      const errorDetail =
        detailMsg ||
        err.response?.data?.error?.message ||
        'Invalid username or password.';
      toast.error(errorDetail);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-[#160E0A] text-[#FBF8F5] flex flex-col justify-between relative overflow-x-hidden font-sans">
      <AmbientBackground />

      <div className="p-6 sm:p-8 flex items-center justify-between max-w-7xl w-full mx-auto relative z-10">
        <Link to="/" className="flex flex-col group">
          <div className="flex items-center gap-2.5">
            <span className="font-extrabold text-2xl tracking-tight text-[#FBF8F5] font-heading">
              MORPHEUS
            </span>
            <span className="px-2 py-0.5 rounded-full text-[10px] font-mono font-medium bg-[#35251E] text-[#EA7957] border border-[#EA7957]/30 shadow-xs">
              v2.4
            </span>
          </div>
          <div className="w-8 h-[3px] bg-[#EA7957] rounded-full mt-1 group-hover:w-12 transition-all duration-300" />
        </Link>
        <ThemeToggle />
      </div>

      <div className="flex-1 flex items-center justify-center p-4 relative z-10">
        <div className="bg-gradient-to-br from-[#3E271C]/52 via-[#29170E]/60 to-[#1C1009]/68 backdrop-blur-2xl rounded-[24px] max-w-md w-full border border-[#FFDABE]/22 shadow-[0_16px_44px_-8px_rgba(0,0,0,0.55),inset_0_1px_0_rgba(255,240,230,0.20)] p-8 sm:p-9 space-y-6">
          <div className="text-center space-y-2">
            <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-[#EA7957]/15 backdrop-blur-md text-[#EA7957] text-[10px] font-mono font-semibold uppercase tracking-wider border border-[#EA7957]/30 shadow-xs">
              <span>Verified Campus Access</span>
            </div>
            <h1 className="text-2xl sm:text-3xl font-extrabold text-[#FBF8F5] font-heading">
              Sign In to Morpheus
            </h1>
            <p className="text-xs text-[#DCCAC0]">
              Access institutional policies, attendance regulations, and academic bylaws.
            </p>
          </div>

          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label className="text-[11px] font-mono text-[#DCCAC0] block mb-1.5 font-medium uppercase tracking-wider">
                Username or Institutional Email
              </label>
              <input
                type="text"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="username or email"
                autoComplete="username"
                className="w-full px-3.5 py-2.5 rounded-xl border border-[#FFDABE]/16 bg-[#160D08]/85 backdrop-blur-md text-[#FBF8F5] text-sm focus:outline-none focus:border-[#EA7957]/70 shadow-inner transition-all placeholder-[#B6A095]"
                required
              />
            </div>

            <div>
              <div className="flex items-center justify-between mb-1.5">
                <label className="text-[11px] font-mono text-[#DCCAC0] font-medium uppercase tracking-wider">
                  Password
                </label>
                <Link
                  to="/forgot-password"
                  className="text-[11px] font-mono font-semibold text-[#EA7957] hover:underline focus:outline-none focus:underline"
                >
                  Forgot Password?
                </Link>
              </div>
              <div className="relative">
                <input
                  type={showPassword ? 'text' : 'password'}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="••••••••••••"
                  autoComplete="current-password"
                  className="w-full px-3.5 py-2.5 pr-10 rounded-xl border border-[#FFDABE]/16 bg-[#160D08]/85 backdrop-blur-md text-[#FBF8F5] text-sm focus:outline-none focus:border-[#EA7957]/70 shadow-inner transition-all placeholder-[#B6A095]"
                  required
                />
                <button
                  type="button"
                  onClick={() => setShowPassword(!showPassword)}
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                  className="absolute right-3 top-1/2 -translate-y-1/2 text-[#B6A095] hover:text-[#FBF8F5] transition-colors p-1"
                >
                  {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                </button>
              </div>
            </div>

            <button
              type="submit"
              disabled={loading}
              className="w-full py-3 rounded-xl bg-gradient-to-r from-[#EA7957] to-[#D46A48] hover:from-[#F58D68] hover:to-[#EA7957] text-white font-mono font-bold uppercase tracking-wider text-xs shadow-[0_4px_16px_rgba(234,121,87,0.35),inset_0_1px_0_rgba(255,255,255,0.25)] border border-white/20 transition-all flex items-center justify-center gap-2 cursor-pointer disabled:opacity-50"
            >
              {loading ? (
                <>
                  <Loader2 className="w-4 h-4 animate-spin" />
                  <span>Authenticating...</span>
                </>
              ) : (
                <>
                  <span>Sign In</span>
                  <ArrowRight className="w-4 h-4" />
                </>
              )}
            </button>
          </form>

          <div className="text-center text-xs text-[#DCCAC0]">
            Don't have an account?{' '}
            <Link to="/register" className="font-semibold text-[#EA7957] hover:underline">
              Create an account
            </Link>
          </div>
        </div>
      </div>

      <div className="p-6 text-center text-xs text-[#B6A095] relative z-10 font-mono">
        MORPHEUS KNOWLEDGE ARCHITECTURE // VERIFIED SECURE
      </div>
    </div>
  );
};
