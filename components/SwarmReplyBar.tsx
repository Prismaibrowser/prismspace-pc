/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import { useRef, useState } from 'react';
import { FileText, Paperclip, Send, Square, X } from 'lucide-react';
import type { SwarmAttachment } from '@/lib/agent-swarm-client';

interface SwarmReplyBarProps {
  onSend: (message: string, attachments: SwarmAttachment[]) => Promise<void> | void;
  busy?: boolean;
  disabled?: boolean;
  onStop?: () => void;
  stopping?: boolean;
  placeholder?: string;
  className?: string;
}

const TEXT_EXTENSIONS = new Set([
  'txt', 'md', 'markdown', 'json', 'csv', 'tsv', 'xml', 'yaml', 'yml',
  'py', 'js', 'jsx', 'ts', 'tsx', 'mjs', 'cjs', 'html', 'htm', 'css',
  'scss', 'c', 'h', 'cpp', 'cc', 'hpp', 'java', 'go', 'rs', 'sql', 'sh', 'ps1',
]);

export async function readAttachmentFile(file: File): Promise<SwarmAttachment> {
  const ext = file.name.split('.').pop()?.toLowerCase() ?? '';
  const isImage = file.type.startsWith('image/') || ['png', 'jpg', 'jpeg', 'webp', 'gif', 'bmp'].includes(ext);
  const isText = !isImage && (file.type.startsWith('text/') || file.type === 'application/json' || TEXT_EXTENSIONS.has(ext));

  if (isImage) {
    const dataUrl = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result ?? ''));
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(file);
    });
    return {
      name: file.name,
      mime_type: file.type || 'image/png',
      size: file.size,
      kind: 'image',
      data_url: dataUrl,
    };
  }

  if (isText) {
    const text = await file.text();
    return {
      name: file.name,
      mime_type: file.type || 'text/plain',
      size: file.size,
      kind: 'text',
      text_content: text.slice(0, 30000),
    };
  }

  const dataUrl = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ''));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
  const base64 = dataUrl.includes(',') ? dataUrl.split(',')[1] : dataUrl;
  return {
    name: file.name,
    mime_type: file.type || 'application/octet-stream',
    size: file.size,
    kind: 'binary',
    base64,
  };
}

export function SwarmReplyBar({
  onSend,
  busy = false,
  disabled = false,
  onStop,
  stopping = false,
  placeholder = 'Reply to agents with changes or feedback…',
  className = '',
}: SwarmReplyBarProps) {
  const [text, setText] = useState('');
  const [attachments, setAttachments] = useState<SwarmAttachment[]>([]);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const handleFilesSelected = async (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0) return;
    const picked = Array.from(fileList).slice(0, Math.max(0, 8 - attachments.length));
    const parsed = await Promise.all(picked.map((f) => readAttachmentFile(f)));
    setAttachments((prev) => [...prev, ...parsed].slice(0, 8));
    if (fileInputRef.current) fileInputRef.current.value = '';
  };

  const handleSubmit = async (e?: React.FormEvent) => {
    e?.preventDefault();
    const trimmed = text.trim();
    if ((!trimmed && attachments.length === 0) || busy || disabled) return;
    const outgoingText = trimmed;
    const outgoingFiles = attachments;
    setText('');
    setAttachments([]);
    try {
      await onSend(outgoingText, outgoingFiles);
    } catch {
      setText(outgoingText);
      setAttachments(outgoingFiles);
    }
  };

  return (
    <form
      onSubmit={handleSubmit}
      className={`flex flex-col gap-2 border-t border-white/[0.08] bg-white/[0.02] px-3.5 py-2.5 backdrop-blur-xl ${className}`}
    >
      {attachments.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5">
          {attachments.map((att, idx) => (
            <div
              key={`${att.name}-${idx}`}
              className="flex max-w-[200px] items-center gap-1.5 rounded-lg border border-white/[0.1] bg-white/[0.05] px-2 py-1 text-[11px] text-white/85"
            >
              {att.kind === 'image' && att.data_url ? (
                <img
                  src={att.data_url}
                  alt={att.name}
                  className="size-4 flex-shrink-0 rounded object-cover"
                />
              ) : (
                <FileText className="size-3.5 flex-shrink-0 text-[#30d158]" />
              )}
              <span className="truncate">{att.name}</span>
              <button
                type="button"
                onClick={() => setAttachments((cur) => cur.filter((_, i) => i !== idx))}
                className="text-white/40 hover:text-white cursor-pointer"
                title="Remove attachment"
              >
                <X className="size-3" />
              </button>
            </div>
          ))}
        </div>
      )}

      <div className="flex items-center gap-2">
        <input
          ref={fileInputRef}
          type="file"
          multiple
          className="hidden"
          onChange={(e) => void handleFilesSelected(e.target.files)}
        />
        <button
          type="button"
          onClick={() => fileInputRef.current?.click()}
          disabled={busy || disabled || attachments.length >= 8}
          className="flex size-8 flex-shrink-0 items-center justify-center rounded-xl border border-white/[0.08] bg-white/[0.04] text-white/65 transition-colors hover:bg-white/[0.08] hover:text-white disabled:opacity-40 cursor-pointer"
          title="Attach image or file for the agents to read"
          aria-label="Attach image or file"
        >
          <Paperclip className="size-3.5" />
        </button>

        <input
          type="text"
          value={text}
          onChange={(e) => setText(e.target.value)}
          disabled={busy || disabled}
          placeholder={placeholder}
          className="h-8 min-w-0 flex-1 rounded-xl bg-white/[0.04] px-3 text-xs text-white placeholder:text-white/35 outline-none ring-1 ring-white/[0.08] transition-colors focus:bg-white/[0.06] focus:ring-white/20 disabled:opacity-50"
        />

        {disabled && onStop && (
          <button
            type="button"
            onClick={onStop}
            disabled={stopping}
            className="inline-flex h-8 shrink-0 items-center justify-center gap-1.5 rounded-xl border border-[#ff453a]/35 bg-[#ff453a]/15 px-3.5 text-xs font-semibold text-[#ff6961] transition-all hover:bg-[#ff453a]/25 active:scale-[0.97] disabled:opacity-50 cursor-pointer"
            title="Stop active agents"
          >
            <Square className="size-3 fill-current" />
            {stopping ? 'Stopping…' : 'Stop'}
          </button>
        )}

        <button
          type="submit"
          disabled={busy || disabled || (!text.trim() && attachments.length === 0)}
          className="inline-flex h-8 shrink-0 items-center justify-center gap-1.5 rounded-xl bg-[#30d158] px-3.5 text-xs font-semibold text-black transition-all hover:opacity-90 active:scale-[0.97] disabled:opacity-40 cursor-pointer"
        >
          <Send className="size-3" />
          {busy ? 'Sending…' : 'Reply'}
        </button>
      </div>
    </form>
  );
}
