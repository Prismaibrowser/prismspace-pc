/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import { useState, useEffect, useRef } from 'react';
import { motion, AnimatePresence } from 'motion/react';
import { Bold, CheckSquare, Download, Italic, List, Plus, X } from 'lucide-react';
import { NotepadIcon } from './ToolIcons';

interface Note {
  id: number;
  title: string;
  content: string;
}

interface NotepadPanelProps {
  onClose: () => void;
}

export function NotepadPanel({ onClose }: NotepadPanelProps) {
  const [notes, setNotes] = useState<Note[]>([
    { id: Date.now(), title: 'Your ideas here', content: '' },
  ]);
  const [currentTab, setCurrentTab] = useState(0);
  const [content, setContent] = useState('');
  const [wordCount, setWordCount] = useState(0);
  const [charCount, setCharCount] = useState(0);
  const [saved, setSaved] = useState(true);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  const [editingTabIdx, setEditingTabIdx] = useState<number | null>(null);
  const [editingTitle, setEditingTitle] = useState('');
  const editInputRef = useRef<HTMLInputElement>(null);
  const isCommittingRef = useRef(false);

  useEffect(() => {
    if (editingTabIdx !== null) {
      const focusAndSelect = () => {
        if (editInputRef.current) {
          editInputRef.current.focus();
          editInputRef.current.select();
        }
      };
      focusAndSelect();
      const raf = requestAnimationFrame(focusAndSelect);
      return () => cancelAnimationFrame(raf);
    }
  }, [editingTabIdx]);

  useEffect(() => {
    const raw = localStorage.getItem('notepadTabs');
    if (raw) {
      try {
        const loaded: Note[] = JSON.parse(raw);
        if (loaded.length > 0) {
          setNotes(loaded);
          setContent(loaded[0].content);
        }
      } catch {
        // ignore corrupt saved notes
      }
    }
  }, []);

  useEffect(() => {
    const words = content.trim() ? content.trim().split(/\s+/).length : 0;
    setWordCount(words);
    setCharCount(content.length);
    setSaved(false);

    const timer = setTimeout(() => {
      setNotes((prev) => {
        const next = [...prev];
        if (next[currentTab]) {
          next[currentTab] = { ...next[currentTab], content };
          localStorage.setItem('notepadTabs', JSON.stringify(next));
        }
        return next;
      });
      setSaved(true);
    }, 600);

    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [content]);

  const switchTab = (index: number) => {
    if (editingTabIdx !== null && editingTabIdx !== index) {
      commitRename(editingTabIdx, editingTitle);
    }
    setNotes((prev) => {
      const next = [...prev];
      if (next[currentTab]) {
        next[currentTab] = { ...next[currentTab], content };
      }
      setCurrentTab(index);
      setContent(next[index]?.content ?? '');
      return next;
    });
  };

  const startEditingTab = (index: number, currentTitle: string, e?: React.MouseEvent) => {
    if (e) e.stopPropagation();
    if (index !== currentTab) switchTab(index);
    setEditingTabIdx(index);
    setEditingTitle(currentTitle);
  };

  const commitRename = (index: number, newTitle: string) => {
    if (isCommittingRef.current) return;
    isCommittingRef.current = true;
    const trimmed = newTitle.trim();
    const finalTitle = trimmed || notes[index]?.title || `Note ${index + 1}`;
    setNotes((prev) => {
      const next = [...prev];
      if (next[index]) {
        next[index] = {
          ...next[index],
          title: finalTitle,
          ...(index === currentTab ? { content } : {}),
        };
        localStorage.setItem('notepadTabs', JSON.stringify(next));
      }
      return next;
    });
    setEditingTabIdx(null);
    setTimeout(() => {
      isCommittingRef.current = false;
    }, 60);
  };

  const cancelRename = () => {
    isCommittingRef.current = true;
    setEditingTabIdx(null);
    setTimeout(() => {
      isCommittingRef.current = false;
    }, 60);
  };

  const addNewTab = () => {
    setEditingTabIdx(null);
    const newNote: Note = {
      id: Date.now(),
      title: `Note ${notes.length + 1}`,
      content: '',
    };
    setNotes((prev) => {
      const next = [...prev, newNote];
      setCurrentTab(next.length - 1);
      setContent('');
      localStorage.setItem('notepadTabs', JSON.stringify(next));
      return next;
    });
  };

  const deleteTab = (index: number, e: React.MouseEvent) => {
    e.stopPropagation();
    if (notes.length === 1) return;
    setEditingTabIdx(null);
    setNotes((prev) => {
      const next = prev.filter((_, i) => i !== index);
      localStorage.setItem('notepadTabs', JSON.stringify(next));
      const newIdx = Math.min(currentTab, next.length - 1);
      setCurrentTab(newIdx);
      setContent(next[newIdx]?.content ?? '');
      return next;
    });
  };

  const downloadNote = () => {
    const blob = new Blob([content], { type: 'text/plain' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${notes[currentTab]?.title ?? 'note'}.txt`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const formatText = (format: 'bold' | 'italic' | 'bullet' | 'checkbox') => {
    const ta = textareaRef.current;
    if (!ta) return;
    const start = ta.selectionStart;
    const end = ta.selectionEnd;
    const sel = content.substring(start, end);

    const map: Record<string, string> = {
      bold: `**${sel}**`,
      italic: `*${sel}*`,
      bullet: `\n• ${sel}`,
      checkbox: `\n☐ ${sel}`,
    };

    const next = content.substring(0, start) + map[format] + content.substring(end);
    setContent(next);

    requestAnimationFrame(() => {
      ta.focus();
      const pos = start + map[format].length;
      ta.setSelectionRange(pos, pos);
    });
  };

  const lineCount = content ? content.split('\n').length : 1;

  return (
    <div className="relative flex h-full flex-col overflow-hidden bg-[#0c0f15] font-sans text-slate-100">
      {/* Header */}
      <header className="flex items-center justify-between gap-3 px-5 pt-4 pb-2.5">
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-white/[0.05] text-[#00df81]">
            <NotepadIcon size={17} />
          </div>
          <div className="min-w-0">
            <h2 className="text-[15px] font-semibold tracking-[-0.015em] text-white leading-tight">
              Notepad
            </h2>
            <div className="mt-0.5 flex items-center gap-1.5 text-xs text-slate-400">
              <span
                className={`size-1.5 rounded-full transition-colors ${
                  saved ? 'bg-[#00df81]' : 'bg-amber-400'
                }`}
                aria-hidden="true"
              />
              <span>{saved ? 'Saved' : 'Saving…'}</span>
            </div>
          </div>
        </div>

        <div className="flex items-center gap-1.5 shrink-0">
          <button
            type="button"
            onClick={downloadNote}
            title="Download note (.txt)"
            aria-label="Download note"
            className="flex size-8 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-white/[0.07] hover:text-white cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#00df81]"
          >
            <Download className="size-4" />
          </button>
          <button
            type="button"
            onClick={onClose}
            title="Close notepad"
            aria-label="Close notepad"
            className="flex size-8 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-white/[0.07] hover:text-white cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#00df81]"
          >
            <X className="size-4" />
          </button>
        </div>
      </header>

      {/* Tabs */}
      <div className="flex items-center gap-1 overflow-x-auto border-b border-white/[0.06] px-5 pb-2 [scrollbar-width:none]">
        <AnimatePresence mode="popLayout" initial={false}>
          {notes.map((note, idx) => {
            const isActive = idx === currentTab;
            const isEditing = editingTabIdx === idx;
            return (
              <motion.div
                key={note.id}
                role="tab"
                tabIndex={0}
                aria-selected={isActive}
                title={isEditing ? undefined : 'Double-click to rename'}
                layout
                initial={{ opacity: 0, scale: 0.96 }}
                animate={{ opacity: 1, scale: 1 }}
                exit={{ opacity: 0, scale: 0.96 }}
                transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
                onClick={() => {
                  if (!isEditing) switchTab(idx);
                }}
                onDoubleClick={(e) => startEditingTab(idx, note.title, e)}
                onKeyDown={(e) => {
                  if (!isEditing && (e.key === 'Enter' || e.key === ' ')) {
                    e.preventDefault();
                    switchTab(idx);
                  }
                }}
                className={`group relative flex shrink-0 items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium whitespace-nowrap transition-colors ${
                  isEditing
                    ? 'bg-white/[0.08]'
                    : isActive
                    ? 'bg-white/[0.08] text-white cursor-pointer'
                    : 'text-slate-400 hover:bg-white/[0.04] hover:text-slate-200 cursor-pointer'
                }`}
              >
                {isActive && !isEditing && (
                  <span
                    className="absolute inset-x-3 bottom-0 h-[1.5px] rounded-full bg-[#00df81]"
                    aria-hidden="true"
                  />
                )}
                {isEditing ? (
                  <input
                    ref={editInputRef}
                    type="text"
                    value={editingTitle}
                    onChange={(e) => setEditingTitle(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === 'Tab') {
                        e.preventDefault();
                        e.stopPropagation();
                        commitRename(idx, editingTitle);
                      } else if (e.key === 'Escape') {
                        e.preventDefault();
                        e.stopPropagation();
                        cancelRename();
                      }
                    }}
                    onBlur={() => commitRename(idx, editingTitle)}
                    onClick={(e) => e.stopPropagation()}
                    onDoubleClick={(e) => e.stopPropagation()}
                    maxLength={40}
                    className="w-28 rounded bg-black/50 px-1.5 py-0.5 text-xs font-medium text-white outline-none ring-1 ring-[#00df81]/60"
                  />
                ) : (
                  <span onDoubleClick={(e) => startEditingTab(idx, note.title, e)}>
                    {note.title}
                  </span>
                )}
                {notes.length > 1 && !isEditing && (
                  <button
                    type="button"
                    aria-label={`Close ${note.title}`}
                    title="Close tab"
                    onClick={(e) => deleteTab(idx, e)}
                    onDoubleClick={(e) => e.stopPropagation()}
                    className="flex size-4 items-center justify-center rounded text-slate-500 opacity-70 transition-colors hover:bg-white/10 hover:text-white group-hover:opacity-100 cursor-pointer"
                  >
                    <X className="size-2.5" />
                  </button>
                )}
              </motion.div>
            );
          })}
        </AnimatePresence>

        <button
          type="button"
          onClick={addNewTab}
          title="New note"
          aria-label="New note tab"
          className="ml-0.5 flex size-7 shrink-0 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-white/[0.06] hover:text-white cursor-pointer"
        >
          <Plus className="size-3.5" />
        </button>
      </div>

      {/* Formatting Toolbar */}
      <div className="flex items-center justify-between gap-2 border-b border-white/[0.05] bg-white/[0.015] px-4 py-1.5">
        <div className="flex items-center gap-0.5 overflow-x-auto [scrollbar-width:none]">
          {(
            [
              { key: 'bold', label: 'Bold', icon: Bold },
              { key: 'italic', label: 'Italic', icon: Italic },
              { key: 'bullet', label: 'List', icon: List },
              { key: 'checkbox', label: 'Checklist', icon: CheckSquare },
            ] as const
          ).map(({ key, label, icon: Icon }) => (
            <button
              key={key}
              type="button"
              onClick={() => formatText(key)}
              title={label}
              aria-label={`Insert ${label}`}
              className="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md px-2 text-xs font-medium whitespace-nowrap text-slate-400 transition-colors hover:bg-white/[0.06] hover:text-slate-100 cursor-pointer active:scale-[0.98]"
            >
              <Icon className="size-3.5 shrink-0" />
              <span>{label}</span>
            </button>
          ))}
        </div>

        <span className="shrink-0 font-mono text-[11px] tabular-nums text-slate-500">
          {wordCount}w
        </span>
      </div>

      {/* Distraction-free Writing Surface */}
      <div className="flex min-h-0 flex-1 flex-col">
        <textarea
          ref={textareaRef}
          id="noteEditor"
          value={content}
          onChange={(e) => setContent(e.target.value)}
          placeholder="Start writing your thoughts…"
          aria-label="Note content"
          className="min-h-0 w-full flex-1 resize-none bg-transparent px-6 py-5 text-[14.5px] leading-[1.72] text-slate-100 placeholder:text-slate-600 outline-none caret-[#00df81]"
        />

        {/* Quiet Footer */}
        <footer className="flex items-center justify-between border-t border-white/[0.045] px-5 py-2 text-[11px] text-slate-500 tabular-nums">
          <span>
            {wordCount} {wordCount === 1 ? 'word' : 'words'} · {charCount} chars · {lineCount}{' '}
            {lineCount === 1 ? 'line' : 'lines'}
          </span>
          <span>Markdown supported</span>
        </footer>
      </div>
    </div>
  );
}
