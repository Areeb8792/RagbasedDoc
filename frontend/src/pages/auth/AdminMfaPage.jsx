import React, { useState, useEffect, useRef } from 'react';
import { Link, useNavigate, useLocation } from 'react-router-dom';
import { useAuth } from '../../context/AuthContext';
import { authService } from '../../services/authService';
import { ThemeToggle } from '../../components/common/ThemeToggle';
import { AmbientBackground } from '../../components/common/AmbientBackground';
import { ShieldCheck, Loader2, ArrowRight, RefreshCw, AlertCircle, Lock } from 'lucide-react';
import toast from 'react-hot-toast';

const MFA_STORAGE_KEY = 'morpheus_admin_mfa_session';

export const AdminMfaPage = () => {
  const location = useLocation();
  const navigate = useNavigate();
  const { verifyAdminLoginOtp } = useAuth();

  const [session, setSession] = useState(() => {
    const locState = location.state;
    if (locState?.challengeId) {
      const data = {
        challengeId: locState.challengeId,
        maskedEmail: locState.maskedEmail || 'your administrator inbox',
        resendCooldown: locState.resendCooldown || 60,
        expiresIn: locState.expiresIn || 300,
        expiryTimestamp: Date.now() + (locState.expiresIn || 300) * 1000,
      };
      sessionStorage.setItem(MFA_STORAGE_KEY, JSON.stringify(data));
      return data;
    }
    const saved = sessionStorage.getItem(MFA_STORAGE_KEY);
    if (saved) {
      try {
        return JSON.parse(saved);
      } catch {
        return null;
      }
    }
    return null;
  });

  const [otp, setOtp] = useState(['', '', '', '', '', '']);
  const [loading, setLoading] = useState(false);
  const [resending, setResending] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [remainingAttempts, setRemainingAttempts] = useState(null);
  const [isLockedOut, setIsLockedOut] = useState(false);

  const [resendCooldown, setResendCooldown] = useState(() => session?.resendCooldown || 60);
  const [expiresIn, setExpiresIn] = useState(() => {
    if (session?.expiryTimestamp) {
      return Math.max(0, Math.floor((session.expiryTimestamp - Date.now()) / 1000));
    }
    return session?.expiresIn || 300;
  });

  const inputRefs = useRef([]);

  useEffect(() => {
    if (inputRefs.current[0]) {
      inputRefs.current[0].focus();
    }
  }, []);

  useEffect(() => {
    if (expiresIn <= 0) return undefined;
    const interval = setInterval(() => {
      setExpiresIn((prev) => {
        if (prev <= 1) {
          clearInterval(interval);
          return 0;
        }
        return prev - 1;
      });
    }, 1000);
    return () => clearInterval(interval);
  }, [expiresIn]);

  useEffect(() => {
    if (resendCooldown <= 0) return undefined;
    const interval = setInterval(() => {
      setResendCooldown((prev) => {
        if (prev <= 1) {
          clearInterval(interval);
          return 0;
        }
        return prev - 1;
      });
    }, 1000);
    return () => clearInterval(interval);
  }, [resendCooldown]);

  const handleDigitChange = (index, value) => {
    if (isLockedOut) return;
    setErrorMsg('');
    const cleaned = value.replace(/\D/g, '');
    if (!cleaned) {
      const nextOtp = [...otp];
      nextOtp[index] = '';
      setOtp(nextOtp);
      return;
    }

    const digit = cleaned.slice(-1);
    const nextOtp = [...otp];
    nextOtp[index] = digit;
    setOtp(nextOtp);

    if (index < 5 && inputRefs.current[index + 1]) {
      inputRefs.current[index + 1].focus();
    }

    const fullCode = nextOtp.join('');
    if (fullCode.length === 6 && !nextOtp.includes('')) {
      handleVerify(fullCode);
    }
  };

  const handleKeyDown = (index, e) => {
    if (e.key === 'Backspace') {
      if (!otp[index] && index > 0 && inputRefs.current[index - 1]) {
        inputRefs.current[index - 1].focus();
      }
    } else if (e.key === 'ArrowLeft' && index > 0) {
      e.preventDefault();
      inputRefs.current[index - 1].focus();
    } else if (e.key === 'ArrowRight' && index < 5) {
      e.preventDefault();
      inputRefs.current[index + 1].focus();
    }
  };

  const handlePaste = (e) => {
    e.preventDefault();
    if (isLockedOut) return;
    const pasteData = e.clipboardData.getData('text').trim();
    const digitsOnly = pasteData.replace(/\D/g, '').slice(0, 6);
    if (!digitsOnly) return;

    const nextOtp = ['', '', '', '', '', ''];
    for (let i = 0; i < digitsOnly.length; i += 1) {
      nextOtp[i] = digitsOnly[i];
    }
    setOtp(nextOtp);

    const focusIndex = Math.min(digitsOnly.length, 5);
    if (inputRefs.current[focusIndex]) {
      inputRefs.current[focusIndex].focus();
    }

    if (digitsOnly.length === 6) {
      handleVerify(digitsOnly);
    }
  };

  const handleVerify = async (codeOverride) => {
    const code = codeOverride || otp.join('');
    if (code.length !== 6) {
      setErrorMsg('Please enter all 6 digits of the administrator verification code.');
      return;
    }
    if (expiresIn <= 0) {
      setErrorMsg('This administrator verification code has expired. Please request a new code.');
      return;
    }
    if (!session?.challengeId) {
      setErrorMsg('Administrator MFA challenge missing. Please return to Sign In.');
      return;
    }

    setLoading(true);
    setErrorMsg('');
    try {
      await verifyAdminLoginOtp({
        challenge_id: session.challengeId,
        otp: code,
      });
      sessionStorage.removeItem(MFA_STORAGE_KEY);
      toast.success('Administrator MFA verified.');
      navigate('/admin', { replace: true });
    } catch (err) {
      const errData = err.response?.data || {};
      const errDetails = errData.error?.details || {};
      const codeVal = errData.code || errData.error?.code || errDetails.code;
      const msg =
        errData.error?.message ||
        errDetails.detail ||
        'Administrator MFA verification failed. Please check the code.';

      setErrorMsg(msg);
      if (errDetails.remaining_attempts !== undefined) {
        setRemainingAttempts(errDetails.remaining_attempts);
      }
      if (err.response?.status === 429 || codeVal === 'too_many_attempts' || codeVal === 'mfa_locked') {
        setIsLockedOut(true);
        setRemainingAttempts(0);
      }
      setOtp(['', '', '', '', '', '']);
      if (inputRefs.current[0]) {
        inputRefs.current[0].focus();
      }
    } finally {
      setLoading(false);
    }
  };

  const handleResend = async () => {
    if (resendCooldown > 0 || resending || isLockedOut) return;
    if (!session?.challengeId) {
      toast.error('MFA session expired. Please sign in again.');
      return;
    }

    setResending(true);
    setErrorMsg('');
    try {
      const res = await authService.resendAdminLoginOtp({
        challenge_id: session.challengeId,
      });
      toast.success(res.message || 'New administrator verification code sent.');

      const newCooldown = res.resend_cooldown || 60;
      const newExpires = res.expires_in || 300;
      const updatedSession = {
        ...session,
        challengeId: res.challenge_id || session.challengeId,
        maskedEmail: res.masked_email || session.maskedEmail,
        resendCooldown: newCooldown,
        expiresIn: newExpires,
        expiryTimestamp: Date.now() + newExpires * 1000,
      };
      setSession(updatedSession);
      sessionStorage.setItem(MFA_STORAGE_KEY, JSON.stringify(updatedSession));
      setResendCooldown(newCooldown);
      setExpiresIn(newExpires);
      setOtp(['', '', '', '', '', '']);
      setRemainingAttempts(null);
      if (inputRefs.current[0]) {
        inputRefs.current[0].focus();
      }
    } catch (err) {
      const errData = err.response?.data || {};
      const errDetails = errData.error?.details || {};
      const msg = errData.error?.message || 'Unable to resend administrator verification code.';
      setErrorMsg(msg);
      toast.error(msg);
      if (errDetails.cooldown_remaining) {
        setResendCooldown(errDetails.cooldown_remaining);
      }
      if (errData.code === 'mfa_locked' || errData.error?.code === 'mfa_locked') {
        setIsLockedOut(true);
      }
    } finally {
      setResending(false);
    }
  };

  const handleReturnToLogin = () => {
    sessionStorage.removeItem(MFA_STORAGE_KEY);
    navigate('/login', { replace: true });
  };

  const formatTime = (seconds) => {
    const mins = Math.floor(seconds / 60);
    const secs = seconds % 60;
    return `${mins.toString().padStart(2, '0')}:${secs.toString().padStart(2, '0')}`;
  };

  if (!session?.challengeId) {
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
          <div className="bg-gradient-to-br from-[#3E271C]/52 via-[#29170E]/60 to-[#1C1009]/68 backdrop-blur-2xl rounded-[24px] max-w-md w-full border border-[#FFDABE]/22 shadow-[0_16px_44px_-8px_rgba(0,0,0,0.55),inset_0_1px_0_rgba(255,240,230,0.20)] p-8 sm:p-9 text-center space-y-5">
            <div className="w-14 h-14 mx-auto rounded-2xl bg-[#EA7957]/15 border border-[#EA7957]/30 flex items-center justify-center text-[#EA7957]">
              <Lock className="w-7 h-7" />
            </div>
            <h2 className="text-xl font-bold font-heading text-[#FBF8F5]">No Active Administrator Challenge</h2>
            <p className="text-xs text-[#DCCAC0] leading-relaxed">
              Sign in with your administrator credentials first to initiate multi-factor verification.
            </p>
            <button
              type="button"
              onClick={handleReturnToLogin}
              className="w-full py-2.5 rounded-xl bg-gradient-to-r from-[#EA7957] to-[#D55F3D] text-white text-xs font-mono font-semibold tracking-wide flex items-center justify-center gap-2 cursor-pointer"
            >
              Return to Sign In <ArrowRight className="w-4 h-4" />
            </button>
          </div>
        </div>
        <div className="p-6 text-center text-[11px] font-mono text-[#D4C2B8] relative z-10">
          MORPHEUS ADMINISTRATOR MFA
        </div>
      </div>
    );
  }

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
              <ShieldCheck className="w-3.5 h-3.5" />
              <span>Administrator Login MFA</span>
            </div>
            <h1 className="text-2xl sm:text-3xl font-extrabold text-[#FBF8F5] font-heading">
              Verify Admin Sign-In
            </h1>
            <p className="text-xs text-[#DCCAC0] leading-relaxed">
              Enter the 6-digit security code dispatched to
            </p>
            <div className="inline-block px-3 py-1 rounded-lg bg-[#241711]/80 border border-[#E7DAD1]/14 text-xs font-mono font-semibold text-[#EA7957]">
              {session.maskedEmail}
            </div>
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              handleVerify();
            }}
            className="space-y-5"
          >
            <div>
              <label
                htmlFor="admin-mfa-digit-0"
                className="text-[11px] font-mono text-[#D4C2B8] block mb-2 font-medium uppercase tracking-wider text-center"
              >
                Enter 6-Digit MFA Code
              </label>
              <div className="flex items-center justify-center gap-2 sm:gap-2.5" role="group" aria-label="Administrator 6-digit verification code">
                {otp.map((digit, index) => (
                  <input
                    key={index}
                    id={`admin-mfa-digit-${index}`}
                    ref={(el) => {
                      inputRefs.current[index] = el;
                    }}
                    type="text"
                    inputMode="numeric"
                    pattern="[0-9]*"
                    maxLength={1}
                    value={digit}
                    aria-label={`MFA digit ${index + 1}`}
                    autoComplete="one-time-code"
                    disabled={loading || expiresIn <= 0 || isLockedOut}
                    onChange={(e) => handleDigitChange(index, e.target.value)}
                    onKeyDown={(e) => handleKeyDown(index, e)}
                    onPaste={handlePaste}
                    className={`w-11 h-13 sm:w-12 sm:h-14 text-center text-xl sm:text-2xl font-mono font-extrabold rounded-xl transition-all duration-200 outline-none
                      ${
                        digit
                          ? 'bg-[#EA7957]/15 border-[#EA7957] text-[#FBF8F5] shadow-[0_0_15px_rgba(234,121,87,0.25)]'
                          : 'bg-[#241711]/70 border-[#E7DAD1]/20 text-[#FBF8F5] hover:border-[#E7DAD1]/40'
                      }
                      border focus:border-[#EA7957] focus:ring-2 focus:ring-[#EA7957]/30 disabled:opacity-50 disabled:cursor-not-allowed`}
                  />
                ))}
              </div>
            </div>

            {errorMsg && (
              <div role="alert" className="p-3 rounded-xl bg-red-500/15 border border-red-500/30 text-red-200 text-xs font-mono flex items-start gap-2">
                <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-red-400" />
                <div className="flex-1">
                  <span>{errorMsg}</span>
                  {remainingAttempts !== null && remainingAttempts > 0 && (
                    <div className="mt-1 text-[11px] text-red-300 font-semibold">
                      {remainingAttempts} attempt{remainingAttempts > 1 ? 's' : ''} remaining before lockout.
                    </div>
                  )}
                </div>
              </div>
            )}

            <div className="flex items-center justify-between text-[11px] font-mono text-[#D4C2B8] px-1">
              <span>Challenge Window</span>
              {isLockedOut ? (
                <span className="text-red-400 font-semibold">Locked Out</span>
              ) : expiresIn > 0 ? (
                <span className="flex items-center gap-1.5 text-[#DCCAC0]">
                  Expires in <span className="font-semibold text-[#EA7957]">{formatTime(expiresIn)}</span>
                </span>
              ) : (
                <span className="text-red-400 font-semibold">Code Expired</span>
              )}
            </div>

            <button
              type="submit"
              disabled={loading || otp.join('').length !== 6 || expiresIn <= 0 || isLockedOut}
              className="w-full py-3 rounded-xl bg-gradient-to-r from-[#EA7957] to-[#D55F3D] hover:from-[#F08A69] hover:to-[#DE6B48] text-white text-xs font-mono font-semibold tracking-wider uppercase flex items-center justify-center gap-2 shadow-[0_4px_20px_rgba(234,121,87,0.30)] transition-all duration-300 disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
            >
              {loading ? (
                <>
                  <Loader2 className="w-4 h-4 animate-spin" />
                  <span>Verifying MFA...</span>
                </>
              ) : (
                <>
                  <span>Complete Admin Sign-In</span>
                  <ArrowRight className="w-4 h-4" />
                </>
              )}
            </button>
          </form>

          <div className="pt-2 border-t border-[#E7DAD1]/10 flex flex-col items-center gap-3">
            <button
              type="button"
              onClick={handleResend}
              disabled={resendCooldown > 0 || resending || isLockedOut}
              className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-[#291A14]/70 hover:bg-[#342219]/80 border border-[#E7DAD1]/14 text-xs font-mono font-medium text-[#EA7957] transition-all duration-200 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
            >
              {resending ? (
                <>
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  <span>Sending New Code...</span>
                </>
              ) : resendCooldown > 0 ? (
                <>
                  <RefreshCw className="w-3.5 h-3.5 opacity-60" />
                  <span>Resend Code in {resendCooldown}s</span>
                </>
              ) : (
                <>
                  <RefreshCw className="w-3.5 h-3.5" />
                  <span>Resend Admin Code</span>
                </>
              )}
            </button>

            <button
              type="button"
              onClick={handleReturnToLogin}
              className="text-[11px] font-mono text-[#D4C2B8] hover:text-[#EA7957] transition-colors cursor-pointer"
            >
              ← Return to Sign In
            </button>
          </div>
        </div>
      </div>

      <div className="p-6 text-center text-[11px] font-mono text-[#D4C2B8] relative z-10">
        MORPHEUS PRIVILEGED ACCESS PROTECTION
      </div>
    </div>
  );
};
