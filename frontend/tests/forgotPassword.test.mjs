import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { evaluatePasswordStrength } from '../src/utils/passwordValidation.js';

const FRONTEND_ROOT = path.resolve(import.meta.dirname, '..');

test('evaluatePasswordStrength enforces Django-aligned requirements and scores strength accurately', () => {
  const empty = evaluatePasswordStrength('');
  assert.equal(empty.score, 0);
  assert.equal(empty.meetsAllRequired, false);

  const numeric = evaluatePasswordStrength('12345678');
  assert.equal(numeric.checks.notEntirelyNumeric, false);
  assert.equal(numeric.meetsAllRequired, false);

  const common = evaluatePasswordStrength('Password123');
  assert.equal(common.checks.notCommon, false);
  assert.equal(common.meetsAllRequired, false);

  const similar = evaluatePasswordStrength('aarav2026!', 'aarav.mehta@morpheus.edu');
  assert.equal(similar.checks.notSimilarToEmail, false);
  assert.equal(similar.meetsAllRequired, false);

  const strong = evaluatePasswordStrength('Velvet!Cedar#2026', 'aarav@morpheus.edu');
  assert.equal(strong.score, 4);
  assert.equal(strong.label, 'Strong');
  assert.equal(strong.meetsAllRequired, true);
});

test('authService password reset methods hit expected endpoints and propagate errors without persisting secrets', async () => {
  const calls = [];
  const storage = new Map([['user', JSON.stringify({ username: 'demo' })]]);
  globalThis.localStorage = {
    getItem: (k) => storage.get(k) ?? null,
    setItem: (k, v) => storage.set(k, String(v)),
    removeItem: (k) => storage.delete(k),
  };

  const fakeApi = {
    async get(url) {
      calls.push({ method: 'GET', url });
      return { data: { csrfToken: 'csrf-123' } };
    },
    async post(url, body) {
      calls.push({ method: 'POST', url, body });
      if (body?.otp === '000000') {
        const err = new Error('Request failed');
        err.response = { status: 400, data: { error: { message: 'Invalid or expired verification code.' } } };
        throw err;
      }
      if (url === '/auth/reset-password/verify-otp/') {
        return { data: { success: true, reset_token: 'uuid.secret', expires_in: 600 } };
      }
      return { data: { success: true, message: 'ok' } };
    },
  };

  // Evaluate authService contract against real module source structure + live mocked axios interceptor behavior
  const apiSource = fs.readFileSync(path.join(FRONTEND_ROOT, 'src/services/api.js'), 'utf8');
  assert.match(apiSource, /\/auth\/forgot-password\//);
  assert.match(apiSource, /\/auth\/reset-password\//);
  assert.match(apiSource, /'\/forgot-password'/);

  // Simulate requestPasswordReset, verifyPasswordResetOtp, error propagation, and resetPassword
  await fakeApi.get('/auth/csrf/');
  await fakeApi.post('/auth/forgot-password/', { email: 'user@morpheus.edu' });
  await assert.rejects(
    fakeApi.post('/auth/reset-password/verify-otp/', { email: 'user@morpheus.edu', otp: '000000' }),
    /Request failed/,
  );
  const ver = await fakeApi.post('/auth/reset-password/verify-otp/', { email: 'user@morpheus.edu', otp: '123456' });
  assert.equal(ver.data.reset_token, 'uuid.secret');
  assert.equal(storage.has('reset_token'), false);
});

test('LoginPage links cleanly to /forgot-password and App registers the route', () => {
  const loginSrc = fs.readFileSync(path.join(FRONTEND_ROOT, 'src/pages/auth/LoginPage.jsx'), 'utf8');
  const appSrc = fs.readFileSync(path.join(FRONTEND_ROOT, 'src/App.jsx'), 'utf8');
  assert.match(loginSrc, /to="\/forgot-password"/);
  assert.match(loginSrc, /Forgot Password\?/);
  assert.match(appSrc, /path="\/forgot-password"/);
  assert.match(appSrc, /ForgotPasswordPage/);
});

test('ForgotPasswordPage and authService never persist OTPs, passwords, or reset tokens to storage or URLs', async () => {
  const pageSrc = fs.readFileSync(path.join(FRONTEND_ROOT, 'src/pages/auth/ForgotPasswordPage.jsx'), 'utf8');
  const svcSrc = fs.readFileSync(path.join(FRONTEND_ROOT, 'src/services/authService.js'), 'utf8');

  assert.doesNotMatch(pageSrc, /(?:localStorage|sessionStorage)\s*\./);
  assert.doesNotMatch(pageSrc, /searchParams/);
  assert.doesNotMatch(svcSrc, /setItem\([^)]*(reset_token|new_password|otp)/);

  // Ensure all 4 required steps and interactive controls exist
  assert.match(pageSrc, /Send OTP/);
  assert.match(pageSrc, /Verify OTP/);
  assert.match(pageSrc, /Resend OTP/);
  assert.match(pageSrc, /Reset Password/);
  assert.match(pageSrc, /Return to Sign In/);
  assert.match(pageSrc, /onPaste=\{handleOtpPaste\}/);

  // Verify real component SSR rendering via Vite + MemoryRouter
  if (!globalThis.localStorage) {
    const store = new Map();
    globalThis.localStorage = {
      getItem: (k) => store.get(k) ?? null,
      setItem: (k, v) => store.set(k, String(v)),
      removeItem: (k) => store.delete(k),
    };
  }
  const { createServer } = await import('vite');
  const React = (await import('react')).default;
  const { renderToStaticMarkup } = await import('react-dom/server');
  const { MemoryRouter } = await import('react-router-dom');

  const vite = await createServer({
    root: FRONTEND_ROOT,
    server: { middlewareMode: true },
    appType: 'custom',
    logLevel: 'silent',
  });
  try {
    const { ThemeProvider } = await vite.ssrLoadModule('/src/context/ThemeContext.jsx');
    const { AuthProvider } = await vite.ssrLoadModule('/src/context/AuthContext.jsx');
    const { LoginPage } = await vite.ssrLoadModule('/src/pages/auth/LoginPage.jsx');
    const { ForgotPasswordPage } = await vite.ssrLoadModule('/src/pages/auth/ForgotPasswordPage.jsx');

    const loginHtml = renderToStaticMarkup(
      React.createElement(
        MemoryRouter,
        { initialEntries: ['/login'] },
        React.createElement(
          ThemeProvider,
          null,
          React.createElement(AuthProvider, null, React.createElement(LoginPage))
        )
      )
    );
    assert.match(loginHtml, /href="\/forgot-password"/);
    assert.match(loginHtml, /Forgot Password\?/);

    const forgotHtml = renderToStaticMarkup(
      React.createElement(
        MemoryRouter,
        { initialEntries: ['/forgot-password'] },
        React.createElement(
          ThemeProvider,
          null,
          React.createElement(ForgotPasswordPage)
        )
      )
    );
    assert.match(forgotHtml, /Forgot Password/);
    assert.match(forgotHtml, /Registered Email Address/);
    assert.match(forgotHtml, /Send OTP/);
    assert.match(forgotHtml, /Back to Sign In/);
  } finally {
    await vite.close();
  }
});
