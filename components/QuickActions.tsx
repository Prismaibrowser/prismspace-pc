/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import { motion } from 'motion/react';
import { FileEdit, CheckSquare2, Maximize2, Mic, MicOff, Sparkles } from 'lucide-react';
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
        initial={{ opacity: 0, y: 16 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.4, delay: 0.25, ease: [0.16, 1, 0.3, 1] }}
      >
        <motion.button
          type="button"
          onClick={onNotepadClick}
          className="prism-btn flex items-center justify-center w-12 h-12 text-slate-300 hover:text-[#00df81] transition-colors cursor-pointer"
          title="Notepad"
          aria-label="Open Notepad"
          whileHover={{ scale: 1.04, borderColor: '#00df81' }}
          whileTap={{ scale: 0.95 }}
          transition={{ type: 'spring', stiffness: 420, damping: 28 }}
        >
          <FileEdit size={20} />
        </motion.button>
        
        <motion.button
          type="button"
          onClick={onTodoClick}
          className="prism-btn flex items-center justify-center w-12 h-12 text-slate-300 hover:text-[#00df81] transition-colors cursor-pointer"
          title="To-Do List"
          aria-label="Open To-Do List"
          whileHover={{ scale: 1.04, borderColor: '#00df81' }}
          whileTap={{ scale: 0.95 }}
          transition={{ type: 'spring', stiffness: 420, damping: 28 }}
        >
          <CheckSquare2 size={20} />
        </motion.button>
      </motion.div>

      {/* ── Bottom-right: Prism Indicator/Launcher | Profile | Fullscreen ── */}
      <motion.div
        className="fixed bottom-4 right-4 sm:bottom-[30px] sm:right-[30px] flex gap-2.5 sm:gap-3 items-center z-[100]"
        initial={{ opacity: 0, y: 16 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.4, delay: 0.3, ease: [0.16, 1, 0.3, 1] }}
      >
        {(showPrismLauncher || wakeListening) && (
          <div className="inline-flex items-center gap-1 rounded-2xl border border-white/[0.1] bg-black/50 p-1 backdrop-blur-xl">
            <motion.button
              type="button"
              onClick={onAskPrismClick}
              className="inline-flex h-10 items-center gap-2 rounded-xl px-3 text-xs font-medium text-slate-200 transition-colors hover:bg-white/[0.08] hover:text-[#00df81] cursor-pointer"
              title={`Ask ${wakePhrase} (Ctrl+Shift+Space)`}
              aria-label={`Ask ${wakePhrase}`}
              whileTap={{ scale: 0.96 }}
            >
              {wakeListening ? (
                <span className="relative flex size-2.5">
                  <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-[#00df81] opacity-75" />
                  <span className="relative inline-flex size-2.5 rounded-full bg-[#00df81]" />
                </span>
              ) : (
                <Sparkles className="size-3.5 text-[#00df81]" />
              )}
              <span>{wakeListening ? `Listening for “${wakePhrase}”` : 'Ask Prism'}</span>
            </motion.button>
            {wakeListening && onStopWakeClick && (
              <button
                type="button"
                onClick={onStopWakeClick}
                title="Stop wake-word microphone listener"
                aria-label="Stop wake-word listener"
                className="inline-flex h-8 items-center gap-1 rounded-lg border border-rose-500/30 bg-rose-500/15 px-2 text-[11px] font-medium text-rose-200 hover:bg-rose-500/25 cursor-pointer"
              >
                <MicOff className="size-3" />
                Stop
              </button>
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

        <motion.button
          type="button"
          onClick={toggleFullscreen}
          className="prism-btn flex items-center justify-center w-12 h-12 text-slate-300 hover:text-[#00df81] transition-colors cursor-pointer"
          title="Toggle Fullscreen"
          aria-label="Toggle Fullscreen"
          whileHover={{ scale: 1.04, borderColor: '#00df81' }}
          whileTap={{ scale: 0.95 }}
          transition={{ type: 'spring', stiffness: 420, damping: 28 }}
        >
          <Maximize2 size={18} />
        </motion.button>
      </motion.div>
    </>
  );
}
