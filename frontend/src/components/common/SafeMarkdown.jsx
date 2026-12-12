import React from 'react';
import ReactMarkdown from 'react-markdown';

const SAFE_URL_PROTOCOLS = new Set(['http:', 'https:', 'mailto:']);

/**
 * Allows only safe relative paths, fragment anchors, and http/https/mailto URLs.
 * Neutralizes javascript:, data:, vbscript:, and unknown URI schemes.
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

const markdownComponents = {
  a: ({ href, children, ...props }) => {
    const safeHref = sanitizeMarkdownUrl(href);
    if (!safeHref) {
      return <span className="underline decoration-dotted text-[#D4C2B8]">{children}</span>;
    }
    return (
      <a
        {...props}
        href={safeHref}
        target="_blank"
        rel="noopener noreferrer"
        className="text-[#EA7957] underline underline-offset-2 hover:text-[#FFDABE]"
      >
        {children}
      </a>
    );
  },
};

export default function SafeMarkdown({ children }) {
  return (
    <ReactMarkdown
      urlTransform={sanitizeMarkdownUrl}
      components={markdownComponents}
    >
      {children}
    </ReactMarkdown>
  );
}
