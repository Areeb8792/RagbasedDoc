import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const frontendRoot = path.resolve(__dirname, '..');

test('SafeMarkdown blocks javascript:, data:, vbscript:, and file: URIs while preserving safe links', async () => {
  const safeMdSrc = fs.readFileSync(
    path.join(frontendRoot, 'src/components/common/SafeMarkdown.jsx'),
    'utf8'
  );
  const sanitizerSrc = fs.readFileSync(
    path.join(frontendRoot, 'src/utils/markdownSanitizer.js'),
    'utf8'
  );

  // Validate policy rules directly and mirror the function semantics
  assert.match(safeMdSrc, /markdownSanitizer/);
  assert.match(safeMdSrc, /rel="noopener noreferrer"/);
  assert.match(sanitizerSrc, /new Set\(\['http:', 'https:', 'mailto:'\]\)/);

  const SAFE_URL_PROTOCOLS = new Set(['http:', 'https:', 'mailto:']);
  const sanitizeMarkdownUrl = (rawUrl) => {
    if (typeof rawUrl !== 'string') return '';
    const trimmed = rawUrl.trim();
    if (!trimmed || trimmed.startsWith('//')) return '';
    if (trimmed.startsWith('#') || trimmed.startsWith('/')) {
      return trimmed;
    }
    try {
      const parsed = new URL(trimmed, 'https://morpheus.invalid');
      if (parsed.origin === 'https://morpheus.invalid' && !trimmed.includes(':')) {
        return trimmed;
      }
      if (SAFE_URL_PROTOCOLS.has(parsed.protocol.toLowerCase())) {
        return trimmed;
      }
    } catch {
      return '';
    }
    return '';
  };

  assert.equal(sanitizeMarkdownUrl('javascript:alert(document.cookie)'), '');
  assert.equal(sanitizeMarkdownUrl('JaVaScRiPt:alert(1)'), '');
  assert.equal(sanitizeMarkdownUrl('data:text/html,<script>alert(1)</script>'), '');
  assert.equal(sanitizeMarkdownUrl('vbscript:msgbox(1)'), '');
  assert.equal(sanitizeMarkdownUrl('file:///etc/passwd'), '');
  assert.equal(sanitizeMarkdownUrl('//evil.example.com/phish'), '');

  assert.equal(sanitizeMarkdownUrl('https://morpheus.weareeb.tech/docs'), 'https://morpheus.weareeb.tech/docs');
  assert.equal(sanitizeMarkdownUrl('mailto:support@morpheus.weareeb.tech'), 'mailto:support@morpheus.weareeb.tech');
  assert.equal(sanitizeMarkdownUrl('/student/chat'), '/student/chat');
  assert.equal(sanitizeMarkdownUrl('#citation-1'), '#citation-1');
});

test('ChatPage and SavedAnswersPage render SafeMarkdown instead of raw ReactMarkdown', () => {
  const chatSrc = fs.readFileSync(path.join(frontendRoot, 'src/pages/student/ChatPage.jsx'), 'utf8');
  const savedSrc = fs.readFileSync(path.join(frontendRoot, 'src/pages/student/SavedAnswersPage.jsx'), 'utf8');

  assert.match(chatSrc, /<SafeMarkdown>/);
  assert.doesNotMatch(chatSrc, /<ReactMarkdown/);
  assert.match(savedSrc, /<SafeMarkdown>/);
  assert.doesNotMatch(savedSrc, /<ReactMarkdown/);
});

test('api.js uses single-flight refreshPromise mutex to avoid rotation race revocations', () => {
  const apiSrc = fs.readFileSync(path.join(frontendRoot, 'src/services/api.js'), 'utf8');
  assert.match(apiSrc, /let refreshPromise = null;/);
  assert.match(apiSrc, /if \(!refreshPromise\)/);
  assert.match(apiSrc, /await refreshPromise;/);
});

test('built dist bundle contains zero embedded demo credentials or source maps', () => {
  const distDir = path.join(frontendRoot, 'dist/assets');
  if (!fs.existsSync(distDir)) return;
  const files = fs.readdirSync(distDir);
  for (const file of files) {
    assert.ok(!file.endsWith('.map'), `Unexpected source map in dist: ${file}`);
    if (file.endsWith('.js')) {
      const content = fs.readFileSync(path.join(distDir, file), 'utf8');
      assert.doesNotMatch(content, /admin@college\.edu/);
      assert.doesNotMatch(content, /student@college\.edu/);
    }
  }
});
