/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import type { ReactNode } from 'react';

function renderInlineMarkdown(text: string): ReactNode[] {
  const tokens: ReactNode[] = [];
  const regex = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let key = 0;

  while ((match = regex.exec(text)) !== null) {
    if (match.index > lastIndex) {
      tokens.push(text.slice(lastIndex, match.index));
    }
    const token = match[0];
    if (token.startsWith('**') && token.endsWith('**')) {
      tokens.push(
        <strong key={`b-${key++}`} className="font-semibold text-slate-100">
          {token.slice(2, -2)}
        </strong>,
      );
    } else if (token.startsWith('`') && token.endsWith('`')) {
      tokens.push(
        <code
          key={`c-${key++}`}
          className="rounded bg-white/[0.07] px-1 py-0.5 font-mono text-[11px] text-slate-200"
        >
          {token.slice(1, -1)}
        </code>,
      );
    }
    lastIndex = match.index + token.length;
  }

  if (lastIndex < text.length) {
    tokens.push(text.slice(lastIndex));
  }
  return tokens;
}

export function ReleaseNotesView({
  notes,
  emptyText = 'No release notes provided for this release.',
}: {
  notes?: string | null;
  emptyText?: string;
}) {
  const trimmed = notes?.trim();
  if (!trimmed) {
    return <p className="text-xs text-slate-400">{emptyText}</p>;
  }

  const lines = trimmed.split('\n').map((l) => l.trimEnd());

  return (
    <div className="space-y-1.5 text-xs leading-relaxed text-slate-300">
      {lines.map((line, index) => {
        const clean = line.trim();
        if (!clean) {
          return <div key={index} className="h-1" />;
        }

        const headingMatch = clean.match(/^#{1,4}\s+(.+)$/);
        if (headingMatch) {
          return (
            <h4
              key={index}
              className="pt-1 first:pt-0 text-[12px] font-semibold tracking-[-0.01em] text-white"
            >
              {headingMatch[1]}
            </h4>
          );
        }

        const bulletMatch = clean.match(/^[-*]\s+(.+)$/);
        if (bulletMatch) {
          return (
            <div key={index} className="flex items-start gap-2 pl-0.5">
              <span
                className="mt-[7px] size-1 shrink-0 rounded-full bg-slate-500"
                aria-hidden="true"
              />
              <span className="min-w-0 flex-1">{renderInlineMarkdown(bulletMatch[1])}</span>
            </div>
          );
        }

        return (
          <p key={index} className="text-slate-300">
            {renderInlineMarkdown(clean)}
          </p>
        );
      })}
    </div>
  );
}
