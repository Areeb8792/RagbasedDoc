import React, { useState, useEffect, useRef } from 'react';
import { Link, useNavigate, useLocation } from 'react-router-dom';
import { useAuth } from '../../context/AuthContext';
import { authService } from '../../services/authService';
import { ThemeToggle } from '../../components/common/ThemeToggle';
import { AmbientBackground } from '../../components/common/AmbientBackground';
import { ShieldCheck, Loader2, ArrowRight, RefreshCw, Mail, AlertCircle, CheckCircle2 } from 'lucide-react';
import toast from 'react-hot-toast';

export const VerifyEmailPage = () => {
  const location = useLocation();
  const navigate = useNavigate();
  const { verifyEmail } = useAuth();

  // Retrieve initial state from navigation or sessionStorage
  const [session, setSession] = useState(() => {
    const locState = location.state;
    if (locState?.challengeId && (locState?.email || locState?.maskedEmail)) {
      const data = {
        challengeId: locState.challengeId,
        email: locState.email || '',
        maskedEmail: locState.maskedEmail || locState.email || '',
        resendCooldown: locState.resendCooldown || 60,
        expiresIn: locState.expiresIn || 300,
        expiryTimestamp: Date.now() + (locState.expiresIn || 300) * 1000,
      };
      sessionStorage.setItem('morpheus_email_verification', JSON.stringify(data));
      return data;
    }
    const saved = sessionStorage.getItem('morpheus_email_verification');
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

  // Timers
  const [resendCooldown, setResendCooldown] = useState(() => {
    return session?.resendCooldown || 60;
  });
  const [expiresIn, setExpiresIn] = useState(() => {
    if (session?.expiryTimestamp) {
      const diff = Math.max(0, Math.floor((session.expiryTimestamp - Date.now()) / 1000));
      return diff;
    }
    return session?.expiresIn || 300;
  });

  const inputRefs = useRef([]);

  // Auto-focus first input on mount
  useEffect(() => {
    if (inputRefs.current[0]) {
      inputRefs.current[0].focus();
    }
  }, []);

  // Expiry countdown timer
  useEffect(() => {
    if (expiresIn <= 0) return;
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

  // Resend cooldown timer
  useEffect(() => {
    if (resendCooldown <= 0) return;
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

  // Handle single digit input
  const handleDigitChange = (index, value) => {
    setErrorMsg('');
    // Allow only numeric characters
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

    // Advance to next input
    if (index < 5 && inputRefs.current[index + 1]) {
      inputRefs.current[index + 1].focus();
    }

    // Auto-submit if all 6 digits are filled
    const fullCode = nextOtp.join('');
    if (fullCode.length === 6 && !nextOtp.includes('')) {
      handleVerify(fullCode);
    }
  };

  // Handle key down (Backspace and Arrow navigation)
  const handleKeyDown = (index, e) => {
    if (e.key === 'Backspace') {
      if (!otp[index] && index > 0 && inputRefs.current[index - 1]) {
        inputRefs.current[index - 1].focus();
      }
    } else if (e.key === 'ArrowLeft' && index > 0) {
      inputRefs.current[index - 1].focus();
    } else if (e.key === 'ArrowRight' && index < 5) {
      inputRefs.current[index + 1].focus();
    }
  };

  // Handle paste of 6-digit code
  const handlePaste = (e) => {
    e.preventDefault();
    const pasteData = e.clipboardData.getData('text').trim();
    const digitsOnly = pasteData.replace(/\D/g, '').slice(0, 6);
    if (!digitsOnly) return;

    const nextOtp = [...otp];
    for (let i = 0; i < digitsOnly.length; i++) {
      nextOtp[i] = digitsOnly[i];
    }
    setOtp(nextOtp);

    // Focus appropriate box
    const focusIndex = Math.min(digitsOnly.length, 5);
    if (inputRefs.current[focusIndex]) {
      inputRefs.current[focusIndex].focus();
    }

    // Auto-submit if full 6 digits
    if (digitsOnly.length === 6) {
      handleVerify(digitsOnly);
    }
  };

  // Perform Verification
  const handleVerify = async (codeOverride) => {
    const code = codeOverride || otp.join('');
    if (code.length !== 6) {
      setErrorMsg('Please enter all 6 digits of the verification code.');
      return;
    }

    if (expiresIn <= 0) {
      setErrorMsg('This verification code has expired. Please request a new one.');
      return;
    }

    if (!session?.challengeId) {
      setErrorMsg('Verification session missing. Please log in or register again.');
      return;
    }

    setLoading(true);
    setErrorMsg('');

    try {
      const res = await verifyEmail({
        challenge_id: session.challengeId,
        email: session.email,
        otp: code,
      });

      toast.success(res.message || 'Email verified successfully! Welcome to Morpheus.');
      sessionStorage.removeItem('morpheus_email_verification');

      // Navigate to destination based on user role
      if (res.user?.role === 'admin' || res.user?.role === 'superadmin') {
        navigate('/admin');
      } else {
        navigate('/student/chat');
      }
    } catch (err) {
      const errDetails = err.response?.data?.error?.details || {};
      const msg = errDetails.detail ||
                  errDetails.otp?.[0] ||
                  err.response?.data?.error?.message ||
                  'Verification failed. Please check your code.';
      setErrorMsg(msg);

      if (errDetails.remaining_attempts !== undefined) {
        setRemainingAttempts(errDetails.remaining_attempts);
      }

      // Highlight/vibrate feedback
      if (inputRefs.current[0]) {
        inputRefs.current[0].focus();
      }
    } finally {
      setLoading(false);
    }
  };

  // Resend OTP
  const handleResend = async () => {
    if (resendCooldown > 0 || resending) return;

    if (!session?.challengeId) {
      toast.error('Session expired. Please log in again.');
      return;
    }

    setResending(true);
    setErrorMsg('');

    try {
      const res = await authService.resendOtp({
        challenge_id: session.challengeId,
        email: session.email,
      });

      toast.success(res.message || 'New verification code sent to your email.');

      // Update challenge ID and reset timers
      const newCooldown = res.resend_cooldown || 60;
      const newExpires = res.expires_in || 300;
      const updatedSession = {
        ...session,
        challengeId: res.challenge_id || session.challengeId,
        resendCooldown: newCooldown,
        expiresIn: newExpires,
        expiryTimestamp: Date.now() + newExpires * 1000,
      };
      setSession(updatedSession);
      sessionStorage.setItem('morpheus_email_verification', JSON.stringify(updatedSession));

      setResendCooldown(newCooldown);
      setExpiresIn(newExpires);
      setOtp(['', '', '', '', '', '']);
      setRemainingAttempts(null);

      if (inputRefs.current[0]) {
        inputRefs.current[0].focus();
      }
    } catch (err) {
      const errDetails = err.response?.data?.error?.details || {};
      const msg = errDetails.detail ||
                  err.response?.data?.error?.message ||
                  'Failed to resend code. Please try again.';
      toast.error(msg);
      setErrorMsg(msg);
    } finally {
      setResending(false);
    }
  };

  // Format seconds to MM:SS
  const formatTime = (seconds) => {
    const mins = Math.floor(seconds / 60);
    const secs = seconds % 60;
    return `${mins.toString().padStart(2, '0')}:${secs.toString().padStart(2, '0')}`;
  };

  // If no session data is found
  if (!session?.challengeId && !session?.email) {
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
              <AlertCircle className="w-7 h-7" />
            </div>
            <h2 className="text-xl font-bold font-heading text-[#FBF8F5]">No Active Verification Session</h2>
            <p className="text-xs text-[#DCCAC0] leading-relaxed">
              No pending email verification request was found. Please log in or register to initiate verification.
            </p>
            <div className="pt-2 flex flex-col gap-2.5">
              <Link
                to="/login"
                className="w-full py-2.5 rounded-xl bg-gradient-to-r from-[#EA7957] to-[#D55F3D] hover:from-[#F08A69] hover:to-[#DE6B48] text-white text-xs font-mono font-semibold tracking-wide flex items-center justify-center gap-2 shadow-lg shadow-[#EA7957]/20 transition-all duration-200"
              >
                Go to Sign In <ArrowRight className="w-4 h-4" />
              </Link>
              <Link
                to="/register"
                className="w-full py-2.5 rounded-xl bg-[#291A14]/70 hover:bg-[#342219]/80 border border-[#E7DAD1]/14 text-[#DCCAC0] text-xs font-mono font-semibold tracking-wide flex items-center justify-center transition-all duration-200"
              >
                Create New Account
              </Link>
            </div>
          </div>
        </div>

        <div className="p-6 text-center text-[11px] font-mono text-[#D4C2B8] relative z-10">
          G38 AI College Assistant · Evidence-First Verification
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-[#160E0A] text-[#FBF8F5] flex flex-col justify-between relative overflow-x-hidden font-sans">
      <AmbientBackground />

      {/* Header */}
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

      {/* Main Glass Card */}
      <div className="flex-1 flex items-center justify-center p-4 relative z-10">
        <div className="bg-gradient-to-br from-[#3E271C]/52 via-[#29170E]/60 to-[#1C1009]/68 backdrop-blur-2xl rounded-[24px] max-w-md w-full border border-[#FFDABE]/22 shadow-[0_16px_44px_-8px_rgba(0,0,0,0.55),inset_0_1px_0_rgba(255,240,230,0.20)] p-8 sm:p-9 space-y-6">
          {/* Header Title */}
          <div className="text-center space-y-2">
            <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-[#EA7957]/15 backdrop-blur-md text-[#EA7957] text-[10px] font-mono font-semibold uppercase tracking-wider border border-[#EA7957]/30 shadow-xs">
              <Mail className="w-3.5 h-3.5" />
              <span>Email Verification</span>
            </div>
            <h1 className="text-2xl sm:text-3xl font-extrabold text-[#FBF8F5] font-heading">
              Verify Your Account
            </h1>
            <p className="text-xs text-[#DCCAC0] leading-relaxed">
              We have sent a 6-digit verification code to
            </p>
            <div className="inline-block px-3 py-1 rounded-lg bg-[#241711]/80 border border-[#E7DAD1]/14 text-xs font-mono font-semibold text-[#EA7957]">
              {session.maskedEmail || session.email}
            </div>
          </div>

          {/* Form */}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              handleVerify();
            }}
            className="space-y-5"
          >
            {/* 6 Digit Input Group */}
            <div>
              <label className="text-[11px] font-mono text-[#D4C2B8] block mb-2 font-medium uppercase tracking-wider text-center">
                Enter 6-Digit Security Code
              </label>
              <div className="flex items-center justify-center gap-2 sm:gap-2.5">
                {otp.map((digit, index) => (
                  <input
                    key={index}
                    ref={(el) => (inputRefs.current[index] = el)}
                    type="text"
                    inputMode="numeric"
                    pattern="[0-9]*"
                    maxLength={1}
                    value={digit}
                    autoComplete="one-time-code"
                    disabled={loading || expiresIn <= 0}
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

            {/* Error Message */}
            {errorMsg && (
              <div className="p-3 rounded-xl bg-red-500/15 border border-red-500/30 text-red-200 text-xs font-mono flex items-start gap-2">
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

            {/* Timer / Expiry Info */}
            <div className="flex items-center justify-between text-[11px] font-mono text-[#D4C2B8] px-1">
              <span>Status</span>
              {expiresIn > 0 ? (
                <span className="flex items-center gap-1.5 text-[#DCCAC0]">
                  Expires in{' '}
                  <span className="font-semibold text-[#EA7957]">
                    {formatTime(expiresIn)}
                  </span>
                </span>
              ) : (
                <span className="text-red-400 font-semibold">Code Expired</span>
              )}
            </div>

            {/* Verify Button */}
            <button
              type="submit"
              disabled={loading || otp.join('').length !== 6 || expiresIn <= 0}
              className="w-full py-3 rounded-xl bg-gradient-to-r from-[#EA7957] to-[#D55F3D] hover:from-[#F08A69] hover:to-[#DE6B48] text-white text-xs font-mono font-semibold tracking-wider uppercase flex items-center justify-center gap-2 shadow-[0_4px_20px_rgba(234,121,87,0.30)] hover:shadow-[0_6px_24px_rgba(234,121,87,0.45)] transition-all duration-300 disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
            >
              {loading ? (
                <>
                  <Loader2 className="w-4 h-4 animate-spin" />
                  <span>Verifying Code...</span>
                </>
              ) : (
                <>
                  <span>Complete Verification</span>
                  <ArrowRight className="w-4 h-4" />
                </>
              )}
            </button>
          </form>

          {/* Resend Section */}
          <div className="pt-2 border-t border-[#E7DAD1]/10 flex flex-col items-center gap-3">
            <div className="text-xs text-[#DCCAC0] text-center">
              Didn't receive the email?
            </div>
            <button
              type="button"
              onClick={handleResend}
              disabled={resendCooldown > 0 || resending}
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
                  <span>Resend Verification Code</span>
                </>
              )}
            </button>

            <div className="flex items-center justify-between w-full pt-2 text-[11px] font-mono text-[#D4C2B8]">
              <Link
                to="/login"
                className="hover:text-[#EA7957] transition-colors"
              >
                ← Back to Sign In
              </Link>
              <Link
                to="/register"
                className="hover:text-[#EA7957] transition-colors"
              >
                Use Different Email
              </Link>
            </div>
          </div>
        </div>
      </div>

      {/* Footer */}
      <div className="p-6 text-center text-[11px] font-mono text-[#D4C2B8] relative z-10">
        G38 AI College Assistant · Evidence-First Verification
      </div>
    </div>
  );
};
