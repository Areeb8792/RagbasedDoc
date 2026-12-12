import React, { useState, useEffect, useRef } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { authService } from '../../services/authService';
import { evaluatePasswordStrength } from '../../utils/passwordValidation';
import { ThemeToggle } from '../../components/common/ThemeToggle';
import { AmbientBackground } from '../../components/common/AmbientBackground';
import {
  ArrowLeft,
  ArrowRight,
  AlertCircle,
  CheckCircle2,
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  Lock,
  Mail,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';
import toast from 'react-hot-toast';

const STEPS = [
  { id: 'request', label: '1. Email' },
  { id: 'verify', label: '2. Verify' },
  { id: 'reset', label: '3. Reset' },
  { id: 'success', label: '4. Done' },
];

export const ForgotPasswordPage = () => {
  const navigate = useNavigate();

  // Keep all reset secrets strictly in memory (never in localStorage, sessionStorage, or URLs)
  const [step, setStep] = useState('request');
  const [email, setEmail] = useState('');
  const [confirmationMessage, setConfirmationMessage] = useState('');

  const [otp, setOtp] = useState(['', '', '', '', '', '']);
  const [resendCooldown, setResendCooldown] = useState(0);
  const [expiresIn, setExpiresIn] = useState(300);

  const [resetToken, setResetToken] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showNewPassword, setShowNewPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);

  const [loading, setLoading] = useState(false);
  const [resending, setResending] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');

  const inputRefs = useRef([]);
  const firstPasswordRef = useRef(null);

  useEffect(() => {
    if (step === 'verify' && inputRefs.current[0]) {
      inputRefs.current[0].focus();
    } else if (step === 'reset' && firstPasswordRef.current) {
      firstPasswordRef.current.focus();
    }
  }, [step]);

  useEffect(() => {
    if (step !== 'verify' || expiresIn <= 0) return undefined;
    const interval = setInterval(() => {
      setExpiresIn((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => clearInterval(interval);
  }, [step, expiresIn]);

  useEffect(() => {
    if (step !== 'verify' || resendCooldown <= 0) return undefined;
    const interval = setInterval(() => {
      setResendCooldown((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => clearInterval(interval);
  }, [step, resendCooldown]);

  const formatTime = (seconds) => {
    const mins = Math.floor(seconds / 60);
    const secs = seconds % 60;
    return `${mins.toString().padStart(2, '0')}:${secs.toString().padStart(2, '0')}`;
  };

  const extractApiError = (err, fallback) => {
    const data = err?.response?.data;
    const details = data?.error?.details || {};
    if (Array.isArray(details?.new_password) && details.new_password.length > 0) {
      return details.new_password[0];
    }
    if (Array.isArray(details?.new_password_confirm) && details.new_password_confirm.length > 0) {
      return details.new_password_confirm[0];
    }
    if (Array.isArray(details?.email) && details.email.length > 0) {
      return details.email[0];
    }
    if (Array.isArray(details?.otp) && details.otp.length > 0) {
      return details.otp[0];
    }
    return data?.error?.message || details?.detail || fallback;
  };

  // Screen 1: Request OTP
  const handleRequestOtp = async (e) => {
    e.preventDefault();
    setErrorMsg('');
    const normalized = email.trim().toLowerCase();
    if (!normalized || !normalized.includes('@')) {
      setErrorMsg('Please enter a valid registered email address.');
      return;
    }

    setLoading(true);
    try {
      const res = await authService.requestPasswordReset(normalized);
      const msg =
        res.message ||
        'If an account exists with this email address, a verification code has been sent.';
      setEmail(normalized);
      setConfirmationMessage(msg);
      setResendCooldown(res.resend_cooldown ?? 60);
      setExpiresIn(res.expires_in ?? 300);
      setOtp(['', '', '', '', '', '']);
      setResetToken('');
      setStep('verify');
      toast.success('Verification request processed.');
    } catch (err) {
      const msg = extractApiError(err, 'Unable to process password reset request. Please try again.');
      setErrorMsg(msg);
      toast.error(msg);
    } finally {
      setLoading(false);
    }
  };

  // Screen 2: OTP input mechanics
  const handleDigitChange = (index, value) => {
    setErrorMsg('');
    const cleaned = value.replace(/\D/g, '');
    if (!cleaned) {
      const next = [...otp];
      next[index] = '';
      setOtp(next);
      return;
    }

    const digit = cleaned.slice(-1);
    const next = [...otp];
    next[index] = digit;
    setOtp(next);

    if (index < 5 && inputRefs.current[index + 1]) {
      inputRefs.current[index + 1].focus();
    }

    const fullCode = next.join('');
    if (fullCode.length === 6 && !next.includes('')) {
      handleVerifyOtp(fullCode);
    }
  };

  const handleOtpKeyDown = (index, e) => {
    if (e.key === 'Backspace') {
      if (!otp[index] && index > 0 && inputRefs.current[index - 1]) {
        inputRefs.current[index - 1].focus();
      }
    } else if (e.key === 'ArrowLeft' && index > 0 && inputRefs.current[index - 1]) {
      e.preventDefault();
      inputRefs.current[index - 1].focus();
    } else if (e.key === 'ArrowRight' && index < 5 && inputRefs.current[index + 1]) {
      e.preventDefault();
      inputRefs.current[index + 1].focus();
    }
  };

  const handleOtpPaste = (e) => {
    e.preventDefault();
    setErrorMsg('');
    const pasteData = e.clipboardData.getData('text').trim();
    const digitsOnly = pasteData.replace(/\D/g, '').slice(0, 6);
    if (!digitsOnly) return;

    const next = ['', '', '', '', '', ''];
    for (let i = 0; i < digitsOnly.length; i += 1) {
      next[i] = digitsOnly[i];
    }
    setOtp(next);

    const focusIdx = Math.min(digitsOnly.length, 5);
    if (inputRefs.current[focusIdx]) {
      inputRefs.current[focusIdx].focus();
    }

    if (digitsOnly.length === 6) {
      handleVerifyOtp(digitsOnly);
    }
  };

  const handleVerifyOtp = async (codeOverride) => {
    const code = codeOverride || otp.join('');
    if (code.length !== 6) {
      setErrorMsg('Please enter all 6 digits of the verification code.');
      return;
    }
    if (expiresIn <= 0) {
      setErrorMsg('This verification code has expired. Please request a new verification code.');
      return;
    }

    setLoading(true);
    setErrorMsg('');
    try {
      const res = await authService.verifyPasswordResetOtp({ email, otp: code });
      if (!res?.reset_token) {
        setErrorMsg('Verification succeeded, but authorization credential was missing. Please retry.');
        return;
      }
      setResetToken(res.reset_token);
      setOtp(['', '', '', '', '', '']);
      setNewPassword('');
      setConfirmPassword('');
      setStep('reset');
      toast.success('Verification code confirmed.');
    } catch (err) {
      const msg = extractApiError(
        err,
        'Invalid or expired verification code. Please check the code or request a new one.'
      );
      setErrorMsg(msg);
      if (inputRefs.current[0]) {
        inputRefs.current[0].focus();
      }
    } finally {
      setLoading(false);
    }
  };

  const handleResendOtp = async () => {
    if (resendCooldown > 0 || resending) return;
    setResending(true);
    setErrorMsg('');
    try {
      const res = await authService.resendPasswordResetOtp({ email });
      setConfirmationMessage(
        res.message ||
          'If an account exists with this email address, a new verification code has been sent.'
      );
      setResendCooldown(res.resend_cooldown ?? 60);
      setExpiresIn(res.expires_in ?? 300);
      setOtp(['', '', '', '', '', '']);
      toast.success('If an account exists, a new verification code has been sent.');
      if (inputRefs.current[0]) {
        inputRefs.current[0].focus();
      }
    } catch (err) {
      const cooldownRem = err?.response?.data?.cooldown_remaining;
      if (cooldownRem) {
        setResendCooldown(cooldownRem);
      }
      const msg = extractApiError(err, 'Unable to resend verification code right now.');
      setErrorMsg(msg);
      toast.error(msg);
    } finally {
      setResending(false);
    }
  };

  // Screen 3: Password strength & reset submit
  const strength = evaluatePasswordStrength(newPassword, email);
  const passwordsMatch = confirmPassword.length === 0 || newPassword === confirmPassword;

  const handleResetPassword = async (e) => {
    e.preventDefault();
    setErrorMsg('');

    if (!resetToken) {
      setErrorMsg('Password reset authorization is missing or expired. Please request a new code.');
      setStep('request');
      return;
    }
    if (newPassword !== confirmPassword) {
      setErrorMsg('Passwords do not match.');
      return;
    }
    if (!strength.meetsAllRequired) {
      setErrorMsg('Please choose a password that meets all security requirements.');
      return;
    }

    setLoading(true);
    try {
      await authService.resetPassword({
        reset_token: resetToken,
        email,
        new_password: newPassword,
        new_password_confirm: confirmPassword,
      });
      // Wipe sensitive state immediately; never auto-login
      setResetToken('');
      setNewPassword('');
      setConfirmPassword('');
      setOtp(['', '', '', '', '', '']);
      setStep('success');
      toast.success('Password reset complete. Please sign in.');
    } catch (err) {
      const errCode = err?.response?.data?.code || err?.response?.data?.error?.code;
      const msg = extractApiError(err, 'Failed to reset password. Please check your password requirements.');
      setErrorMsg(msg);
      if (['invalid_reset_token', 'reset_token_consumed', 'reset_token_expired'].includes(errCode)) {
        setResetToken('');
      }
    } finally {
      setLoading(false);
    }
  };

  const strengthBarColors = [
    'bg-[#E7DAD1]/25',
    'bg-red-400',
    'bg-amber-400',
    'bg-[#EA7957]',
    'bg-[#8EC47E]',
  ];

  const currentStepIdx = STEPS.findIndex((s) => s.id === step);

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

      {/* Main Card */}
      <div className="flex-1 flex items-center justify-center p-4 relative z-10">
        <div className="bg-gradient-to-br from-[#3E271C]/52 via-[#29170E]/60 to-[#1C1009]/68 backdrop-blur-2xl rounded-[24px] max-w-md w-full border border-[#FFDABE]/22 shadow-[0_16px_44px_-8px_rgba(0,0,0,0.55),inset_0_1px_0_rgba(255,240,230,0.20)] p-8 sm:p-9 space-y-6">
          {/* Progress Steps */}
          <div className="flex items-center justify-between gap-1.5" aria-label="Password reset steps">
            {STEPS.map((item, idx) => {
              const active = idx === currentStepIdx;
              const completed = idx < currentStepIdx;
              return (
                <div
                  key={item.id}
                  className={`flex-1 text-center py-1 px-1.5 rounded-lg text-[10px] font-mono uppercase tracking-wider border transition-colors ${
                    active
                      ? 'bg-[#EA7957]/20 text-[#FFDABE] border-[#EA7957]/50 font-semibold'
                      : completed
                        ? 'bg-[#2E5A36]/25 text-[#BDD9B0] border-[#BDD9B0]/30'
                        : 'bg-[#160D08]/50 text-[#B6A095]/75 border-[#FFDABE]/10'
                  }`}
                >
                  {item.label}
                </div>
              );
            })}
          </div>

          {errorMsg && (
            <div
              role="alert"
              className="flex items-start gap-2.5 p-3 rounded-xl bg-red-500/12 border border-red-400/35 text-xs text-red-200 leading-relaxed"
            >
              <AlertCircle className="w-4 h-4 shrink-0 text-red-400 mt-0.5" />
              <span>{errorMsg}</span>
            </div>
          )}

          {/* Screen 1 — Forgot Password */}
          {step === 'request' && (
            <div className="space-y-5">
              <div className="text-center space-y-2">
                <div className="w-12 h-12 mx-auto rounded-2xl bg-[#EA7957]/15 border border-[#EA7957]/30 flex items-center justify-center text-[#EA7957]">
                  <KeyRound className="w-6 h-6" />
                </div>
                <h1 className="text-2xl font-extrabold text-[#FBF8F5] font-heading">
                  Forgot Password
                </h1>
                <p className="text-xs text-[#DCCAC0] leading-relaxed">
                  Enter your registered email address and we will send a single-use 6-digit verification code if your account is eligible.
                </p>
              </div>

              <form onSubmit={handleRequestOtp} className="space-y-4">
                <div>
                  <label
                    htmlFor="forgot-email"
                    className="text-[11px] font-mono text-[#DCCAC0] block mb-1.5 font-medium uppercase tracking-wider"
                  >
                    Registered Email Address
                  </label>
                  <div className="relative">
                    <Mail className="w-4 h-4 text-[#B6A095] absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                    <input
                      id="forgot-email"
                      type="email"
                      value={email}
                      onChange={(e) => {
                        setEmail(e.target.value);
                        setErrorMsg('');
                      }}
                      placeholder="you@morpheus.edu"
                      autoComplete="email"
                      className="w-full pl-10 pr-3.5 py-2.5 rounded-xl border border-[#FFDABE]/16 bg-[#160D08]/85 backdrop-blur-md text-[#FBF8F5] text-sm focus:outline-none focus:border-[#EA7957]/70 shadow-inner transition-all placeholder-[#B6A095]"
                      required
                    />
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
                      <span>Sending Code...</span>
                    </>
                  ) : (
                    <>
                      <span>Send OTP</span>
                      <ArrowRight className="w-4 h-4" />
                    </>
                  )}
                </button>
              </form>

              <div className="text-center pt-1">
                <Link
                  to="/login"
                  className="inline-flex items-center gap-1.5 text-xs font-mono text-[#EA7957] hover:underline"
                >
                  <ArrowLeft className="w-3.5 h-3.5" />
                  <span>Back to Sign In</span>
                </Link>
              </div>
            </div>
          )}

          {/* Screen 2 — OTP Verification */}
          {step === 'verify' && (
            <div className="space-y-5">
              <div className="text-center space-y-2">
                <div className="w-12 h-12 mx-auto rounded-2xl bg-[#EA7957]/15 border border-[#EA7957]/30 flex items-center justify-center text-[#EA7957]">
                  <ShieldCheck className="w-6 h-6" />
                </div>
                <h1 className="text-2xl font-extrabold text-[#FBF8F5] font-heading">
                  Verify Reset Code
                </h1>
                <p className="text-xs text-[#DCCAC0] leading-relaxed">
                  {confirmationMessage ||
                    'If an account exists with this email address, a verification code has been sent.'}
                </p>
                <p className="text-[11px] font-mono text-[#B6A095]">
                  Target: <span className="text-[#FFDABE]">{email}</span>
                </p>
              </div>

              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  handleVerifyOtp();
                }}
                className="space-y-4"
              >
                <div className="flex items-center justify-between gap-2" onPaste={handleOtpPaste}>
                  {otp.map((digit, index) => (
                    <input
                      key={index}
                      ref={(el) => {
                        inputRefs.current[index] = el;
                      }}
                      type="text"
                      inputMode="numeric"
                      pattern="[0-9]*"
                      maxLength={1}
                      value={digit}
                      onChange={(e) => handleDigitChange(index, e.target.value)}
                      onKeyDown={(e) => handleOtpKeyDown(index, e)}
                      aria-label={`Verification code digit ${index + 1} of 6`}
                      className="w-11 h-12 sm:w-12 sm:h-14 text-center text-lg font-mono font-bold rounded-xl border border-[#FFDABE]/22 bg-[#160D08]/90 text-[#FBF8F5] focus:outline-none focus:border-[#EA7957] focus:ring-2 focus:ring-[#EA7957]/30 transition-all shadow-inner"
                    />
                  ))}
                </div>

                <div className="flex items-center justify-between text-[11px] font-mono text-[#DCCAC0]">
                  <span>
                    {expiresIn > 0 ? (
                      <>
                        Expires in <span className="text-[#EA7957] font-semibold">{formatTime(expiresIn)}</span>
                      </>
                    ) : (
                      <span className="text-red-300 font-semibold">Code expired — request a new one</span>
                    )}
                  </span>

                  <button
                    type="button"
                    onClick={handleResendOtp}
                    disabled={resendCooldown > 0 || resending}
                    className="inline-flex items-center gap-1.5 text-[#EA7957] hover:underline disabled:text-[#B6A095]/60 disabled:no-underline cursor-pointer disabled:cursor-not-allowed"
                  >
                    <RefreshCw className={`w-3 h-3 ${resending ? 'animate-spin' : ''}`} />
                    <span>
                      {resending
                        ? 'Sending...'
                        : resendCooldown > 0
                          ? `Resend in ${resendCooldown}s`
                          : 'Resend OTP'}
                    </span>
                  </button>
                </div>

                <button
                  type="submit"
                  disabled={loading || otp.join('').length !== 6}
                  className="w-full py-3 rounded-xl bg-gradient-to-r from-[#EA7957] to-[#D46A48] hover:from-[#F58D68] hover:to-[#EA7957] text-white font-mono font-bold uppercase tracking-wider text-xs shadow-[0_4px_16px_rgba(234,121,87,0.35),inset_0_1px_0_rgba(255,255,255,0.25)] border border-white/20 transition-all flex items-center justify-center gap-2 cursor-pointer disabled:opacity-50"
                >
                  {loading ? (
                    <>
                      <Loader2 className="w-4 h-4 animate-spin" />
                      <span>Verifying...</span>
                    </>
                  ) : (
                    <>
                      <span>Verify OTP</span>
                      <ArrowRight className="w-4 h-4" />
                    </>
                  )}
                </button>
              </form>

              <div className="flex items-center justify-between text-xs pt-1">
                <button
                  type="button"
                  onClick={() => {
                    setErrorMsg('');
                    setOtp(['', '', '', '', '', '']);
                    setStep('request');
                  }}
                  className="font-mono text-[#DCCAC0] hover:text-[#FBF8F5] hover:underline cursor-pointer"
                >
                  Use another email
                </button>
                <Link to="/login" className="font-mono text-[#EA7957] hover:underline">
                  Back to Sign In
                </Link>
              </div>
            </div>
          )}

          {/* Screen 3 — Reset Password */}
          {step === 'reset' && (
            <div className="space-y-5">
              <div className="text-center space-y-2">
                <div className="w-12 h-12 mx-auto rounded-2xl bg-[#EA7957]/15 border border-[#EA7957]/30 flex items-center justify-center text-[#EA7957]">
                  <Lock className="w-6 h-6" />
                </div>
                <h1 className="text-2xl font-extrabold text-[#FBF8F5] font-heading">
                  Set New Password
                </h1>
                <p className="text-xs text-[#DCCAC0] leading-relaxed">
                  Choose a strong new password for <span className="text-[#FFDABE] font-mono">{email}</span>. All existing sessions will be signed out.
                </p>
              </div>

              <form onSubmit={handleResetPassword} className="space-y-4">
                <div>
                  <label
                    htmlFor="new-password"
                    className="text-[11px] font-mono text-[#DCCAC0] block mb-1.5 font-medium uppercase tracking-wider"
                  >
                    New Password
                  </label>
                  <div className="relative">
                    <input
                      id="new-password"
                      ref={firstPasswordRef}
                      type={showNewPassword ? 'text' : 'password'}
                      value={newPassword}
                      onChange={(e) => {
                        setNewPassword(e.target.value);
                        setErrorMsg('');
                      }}
                      placeholder="Enter new password"
                      autoComplete="new-password"
                      className="w-full px-3.5 py-2.5 pr-10 rounded-xl border border-[#FFDABE]/16 bg-[#160D08]/85 backdrop-blur-md text-[#FBF8F5] text-sm focus:outline-none focus:border-[#EA7957]/70 shadow-inner transition-all placeholder-[#B6A095]"
                      required
                    />
                    <button
                      type="button"
                      onClick={() => setShowNewPassword((prev) => !prev)}
                      aria-label={showNewPassword ? 'Hide new password' : 'Show new password'}
                      className="absolute right-3 top-1/2 -translate-y-1/2 text-[#B6A095] hover:text-[#FBF8F5] p-1 cursor-pointer"
                    >
                      {showNewPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                    </button>
                  </div>

                  {/* Strength Indicator */}
                  <div className="mt-2.5 space-y-1.5">
                    <div className="flex items-center justify-between text-[10px] font-mono">
                      <span className="text-[#B6A095] uppercase">Password Strength</span>
                      <span className="text-[#FFDABE] font-semibold">{strength.label}</span>
                    </div>
                    <div className="grid grid-cols-4 gap-1.5" aria-hidden="true">
                      {[1, 2, 3, 4].map((level) => (
                        <div
                          key={level}
                          className={`h-1.5 rounded-full transition-all ${
                            strength.score >= level ? strengthBarColors[strength.score] : 'bg-[#FFDABE]/12'
                          }`}
                        />
                      ))}
                    </div>
                  </div>
                </div>

                {/* Password Requirements Checklist */}
                <ul className="space-y-1 text-[11px] font-mono bg-[#160D08]/55 rounded-xl p-3 border border-[#FFDABE]/12">
                  <li className={strength.checks.minLength ? 'text-[#BDD9B0]' : 'text-[#B6A095]'}>
                    {strength.checks.minLength ? '✓' : '•'} At least 8 characters
                  </li>
                  <li className={strength.checks.hasLetterAndDigit ? 'text-[#BDD9B0]' : 'text-[#B6A095]'}>
                    {strength.checks.hasLetterAndDigit ? '✓' : '•'} Includes letters and numbers
                  </li>
                  <li className={strength.checks.notSimilarToEmail ? 'text-[#BDD9B0]' : 'text-red-300'}>
                    {strength.checks.notSimilarToEmail ? '✓' : '•'} Distinct from your email address
                  </li>
                  <li className={strength.checks.notCommon ? 'text-[#BDD9B0]' : 'text-red-300'}>
                    {strength.checks.notCommon ? '✓' : '•'} Not a commonly guessed password
                  </li>
                </ul>

                <div>
                  <label
                    htmlFor="confirm-password"
                    className="text-[11px] font-mono text-[#DCCAC0] block mb-1.5 font-medium uppercase tracking-wider"
                  >
                    Confirm New Password
                  </label>
                  <div className="relative">
                    <input
                      id="confirm-password"
                      type={showConfirmPassword ? 'text' : 'password'}
                      value={confirmPassword}
                      onChange={(e) => {
                        setConfirmPassword(e.target.value);
                        setErrorMsg('');
                      }}
                      placeholder="Re-enter new password"
                      autoComplete="new-password"
                      className="w-full px-3.5 py-2.5 pr-10 rounded-xl border border-[#FFDABE]/16 bg-[#160D08]/85 backdrop-blur-md text-[#FBF8F5] text-sm focus:outline-none focus:border-[#EA7957]/70 shadow-inner transition-all placeholder-[#B6A095]"
                      required
                    />
                    <button
                      type="button"
                      onClick={() => setShowConfirmPassword((prev) => !prev)}
                      aria-label={showConfirmPassword ? 'Hide confirm password' : 'Show confirm password'}
                      className="absolute right-3 top-1/2 -translate-y-1/2 text-[#B6A095] hover:text-[#FBF8F5] p-1 cursor-pointer"
                    >
                      {showConfirmPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                    </button>
                  </div>
                  {!passwordsMatch && (
                    <p className="text-[11px] font-mono text-red-300 mt-1.5">
                      Passwords do not match.
                    </p>
                  )}
                </div>

                <button
                  type="submit"
                  disabled={loading || !passwordsMatch}
                  className="w-full py-3 rounded-xl bg-gradient-to-r from-[#EA7957] to-[#D46A48] hover:from-[#F58D68] hover:to-[#EA7957] text-white font-mono font-bold uppercase tracking-wider text-xs shadow-[0_4px_16px_rgba(234,121,87,0.35),inset_0_1px_0_rgba(255,255,255,0.25)] border border-white/20 transition-all flex items-center justify-center gap-2 cursor-pointer disabled:opacity-50"
                >
                  {loading ? (
                    <>
                      <Loader2 className="w-4 h-4 animate-spin" />
                      <span>Updating Password...</span>
                    </>
                  ) : (
                    <>
                      <span>Reset Password</span>
                      <ArrowRight className="w-4 h-4" />
                    </>
                  )}
                </button>
              </form>

              <div className="text-center pt-1">
                <button
                  type="button"
                  onClick={() => {
                    setResetToken('');
                    setNewPassword('');
                    setConfirmPassword('');
                    setErrorMsg('');
                    setStep('request');
                  }}
                  className="text-xs font-mono text-[#DCCAC0] hover:text-[#FBF8F5] hover:underline cursor-pointer"
                >
                  Start over with a new code
                </button>
              </div>
            </div>
          )}

          {/* Screen 4 — Success */}
          {step === 'success' && (
            <div className="text-center space-y-5 py-2">
              <div className="w-14 h-14 mx-auto rounded-2xl bg-[#2E5A36]/30 border border-[#BDD9B0]/40 flex items-center justify-center text-[#BDD9B0]">
                <CheckCircle2 className="w-8 h-8" />
              </div>
              <div className="space-y-2">
                <h1 className="text-2xl font-extrabold text-[#FBF8F5] font-heading">
                  Password Reset Complete
                </h1>
                <p className="text-xs text-[#DCCAC0] leading-relaxed">
                  Your password has been updated securely and all previous sessions have been signed out. Please sign in with your new password.
                </p>
              </div>

              <button
                type="button"
                onClick={() => navigate('/login', { replace: true })}
                className="w-full py-3 rounded-xl bg-gradient-to-r from-[#EA7957] to-[#D46A48] hover:from-[#F58D68] hover:to-[#EA7957] text-white font-mono font-bold uppercase tracking-wider text-xs shadow-[0_4px_16px_rgba(234,121,87,0.35),inset_0_1px_0_rgba(255,255,255,0.25)] border border-white/20 transition-all flex items-center justify-center gap-2 cursor-pointer"
              >
                <span>Return to Sign In</span>
                <ArrowRight className="w-4 h-4" />
              </button>
            </div>
          )}
        </div>
      </div>

      <div className="p-6 text-center text-xs text-[#B6A095] relative z-10 font-mono">
        MORPHEUS KNOWLEDGE ARCHITECTURE // ACCOUNT RECOVERY
      </div>
    </div>
  );
};
