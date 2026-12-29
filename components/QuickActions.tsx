/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import { motion } from 'motion/react';
import { FileEdit, CheckSquare2, Maximize2, MicOff } from 'lucide-react';
import ProfileDropdown from '@/components/kokonutui/profile-dropdown';
import { useUserProfile } from '@/lib/hooks/useUserProfile';

interface QuickActionsProps {
  onSettingsClick?: () => void;
  onNotepadClick?: () => void;
  onTodoClick?: () => void;
  onAskPrismClick?: () => void;
  showPrismLauncher?: boolean;
  wakeListening?: boolean;
  wakePhrase?: string;
  onStopWakeClick?: () => void;
}

/** Crisp geometric Prism diamond mark — distinct from generic AI sparkles. */
function PrismMark({ active = false }: { active?: boolean }) {
  return (
    <svg
      width="15"
      height="15"
      viewBox="0 0 20 20"
      fill="none"
      aria-hidden="true"
      className={`shrink-0 transition-colors duration-150 ${
        active ? 'text-[#00df81]' : 'text-slate-300 group-hover/prism:text-[#00df81]'
      }`}
    >
      <path
        d="M10 2.25L17.25 14.75H2.75L10 2.25Z"
        stroke="currentColor"
        strokeWidth="1.65"
        strokeLinejoin="round"
      />
      <path
        d="M10 2.25V14.75M6.35 8.5L13.65 8.5"
        stroke="currentColor"
        strokeWidth="1.2"
        strokeLinecap="round"
        opacity="0.55"
      />
    </svg>
  );
}

export function QuickActions({
  onSettingsClick,
  onNotepadClick,
  onTodoClick,
  onAskPrismClick,
  showPrismLauncher = true,
  wakeListening = false,
  wakePhrase = 'Prism',
  onStopWakeClick,
}: QuickActionsProps) {
  const { profile } = useUserProfile();

  const toggleFullscreen = () => {
    if (!document.fullscreenElement) {
      document.documentElement.requestFullscreen();
    } else {
      document.exitFullscreen();
    }
  };

  return (
    <>
      {/* ── Bottom-left: Notepad & To-Do ── */}
      <motion.div
        className="fixed bottom-4 left-4 sm:bottom-[30px] sm:left-[30px] flex gap-2.5 sm:gap-3 items-center z-[100]"
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.3, ease: [0.16, 1, 0.3, 1] }}
      >
        <button
          type="button"
          onClick={onNotepadClick}
          className="prism-btn flex items-center justify-center w-12 h-12 text-slate-300 hover:text-[#00df81] cursor-pointer"
          title="Notepad"
          aria-label="Open Notepad"
        >
          <FileEdit size={19} />
        </button>

        <button
          type="button"
          onClick={onTodoClick}
          className="prism-btn flex items-center justify-center w-12 h-12 text-slate-300 hover:text-[#00df81] cursor-pointer"
          title="To-Do List"
          aria-label="Open To-Do List"
        >
          <CheckSquare2 size={19} />
        </button>
      </motion.div>

      {/* ── Bottom-right: Integrated Ask Prism | Profile | Fullscreen ── */}
      <motion.div
        className="fixed bottom-4 right-4 sm:bottom-[30px] sm:right-[30px] flex gap-2.5 sm:gap-3 items-center z-[100]"
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.3, delay: 0.04, ease: [0.16, 1, 0.3, 1] }}
      >
        {(showPrismLauncher || wakeListening) && (
          <div className="prism-btn group/prism flex h-12 items-center overflow-hidden">
            <button
              type="button"
              onClick={onAskPrismClick}
              title={`Ask ${wakePhrase} (Ctrl+Shift+Space)`}
              aria-label={`Ask ${wakePhrase}`}
              className="flex h-full items-center gap-2.5 px-3.5 font-sans text-[13px] font-semibold tracking-[-0.01em] text-slate-100 transition-colors hover:text-white cursor-pointer"
            >
              {wakeListening ? (
                <span className="relative flex size-2 shrink-0" aria-hidden="true">
                  <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[#00df81] opacity-70" />
                  <span className="relative inline-flex size-2 rounded-full bg-[#00df81]" />
                </span>
              ) : (
                <PrismMark active={wakeListening} />
              )}
              <span className="whitespace-nowrap">
                {wakeListening ? `Listening for “${wakePhrase}”` : 'Ask Prism'}
              </span>
            </button>

            {wakeListening && onStopWakeClick && (
              <>
                <span className="h-5 w-px bg-white/[0.08]" aria-hidden="true" />
                <button
                  type="button"
                  onClick={onStopWakeClick}
                  title="Stop wake-word microphone listener"
                  aria-label="Stop wake-word listener"
                  className="flex h-full items-center gap-1.5 px-3 font-sans text-xs font-medium text-rose-300 transition-colors hover:bg-rose-500/12 hover:text-rose-200 cursor-pointer"
                >
                  <MicOff className="size-3.5" />
                  <span className="hidden sm:inline">Stop</span>
                </button>
              </>
            )}
          </div>
        )}

        <ProfileDropdown
          data={{
            name: profile?.username || 'User',
            avatar: profile?.avatar || 'modern:zenith',
          }}
          onSettingsClick={onSettingsClick}
        />

        <button
          type="button"
          onClick={toggleFullscreen}
          className="prism-btn flex items-center justify-center w-12 h-12 text-slate-300 hover:text-[#00df81] cursor-pointer"
          title="Toggle Fullscreen"
          aria-label="Toggle Fullscreen"
        >
          <Maximize2 size={18} />
        </button>
      </motion.div>
    </>
  );
}
