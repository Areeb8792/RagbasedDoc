import React from 'react';
import ReactMarkdown from 'react-markdown';
import { sanitizeMarkdownUrl } from '../../utils/markdownSanitizer';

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
