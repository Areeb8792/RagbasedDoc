const SAFE_URL_PROTOCOLS = new Set(['http:', 'https:', 'mailto:']);

/**
 * Allows only safe relative paths, fragment anchors, and http/https/mailto URLs.
 * Neutralizes javascript:, data:, vbscript:, file:, and protocol-relative // URIs.
 */
export function sanitizeMarkdownUrl(rawUrl) {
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
}
