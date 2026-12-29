/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import NumberFlow from '@number-flow/react';
import { AnimatePresence, motion } from 'motion/react';
import { Check, Pause, Play, RotateCcw, SlidersHorizontal, X } from 'lucide-react';
import { PomodoroIcon } from './ToolIcons';
import { useEffect, useRef, useState } from 'react';
import { getRemainingSeconds, loadPomodoroState, savePomodoroState } from '@/lib/pomodoro-state';

interface PomodoroTimerProps {
  onClose: () => void;
}

const MODES = [
  { id: 'focus', label: 'Focus', minutes: 25 },
  { id: 'short', label: 'Short Break', minutes: 5 },
  { id: 'long', label: 'Long Break', minutes: 15 },
] as const;

type ModeId = (typeof MODES)[number]['id'];

export function PomodoroTimer({ onClose }: PomodoroTimerProps) {
  const [savedTimer] = useState(() => loadPomodoroState());
  const savedModeId =
    savedTimer?.modeId && MODES.some((mode) => mode.id === savedTimer.modeId)
      ? savedTimer.modeId
      : 'focus';
  const savedCount = savedTimer ? getRemainingSeconds(savedTimer) : 25 * 60;

  const [modeId, setModeId] = useState<ModeId>(savedModeId);
  const [totalSeconds, setTotalSeconds] = useState(savedTimer?.totalSeconds ?? 25 * 60);
  const [count, setCount] = useState(savedCount);
  const [isPaused, setIsPaused] = useState(!(savedTimer?.isRunning && savedCount > 0));
  const [resetTrigger, setResetTrigger] = useState(0);
  const [showSettings, setShowSettings] = useState(false);
  const [draftMinutes, setDraftMinutes] = useState(25);
  const inputRef = useRef<HTMLInputElement>(null);
  const hasInitializedRef = useRef(false);
  const endsAtRef = useRef<number | null>(savedTimer?.isRunning ? savedTimer.endsAt : null);

  useEffect(() => {
    if (isPaused) return;
    const id = setInterval(() => {
      setCount((c) => {
        if (c <= 1) {
          setIsPaused(true);
          return 0;
        }
        return c - 1;
      });
    }, 1000);
    return () => clearInterval(id);
  }, [isPaused]);

  useEffect(() => {
    if (!hasInitializedRef.current) {
      hasInitializedRef.current = true;
      return;
    }
    setCount(totalSeconds);
    setIsPaused(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resetTrigger]);

  useEffect(() => {
    const active = !isPaused && count > 0;
    if (active && !endsAtRef.current) {
      endsAtRef.current = Date.now() + count * 1000;
    }
    if (!active) endsAtRef.current = null;

    savePomodoroState({
      modeId,
      totalSeconds,
      remainingSeconds: count,
      isRunning: active,
      endsAt: endsAtRef.current,
    });
  }, [count, isPaused, modeId, totalSeconds]);

  const handleModeSelect = (id: ModeId, defaultMinutes: number) => {
    setModeId(id);
    const nextSeconds = defaultMinutes * 60;
    setTotalSeconds(nextSeconds);
    setCount(nextSeconds);
    setIsPaused(true);
    setResetTrigger((p) => p + 1);
  };

  const handleReset = () => {
    setCount(totalSeconds);
    setIsPaused(true);
    setResetTrigger((p) => p + 1);
  };

  const openSettings = () => {
    setDraftMinutes(Math.round(totalSeconds / 60));
    setShowSettings(true);
    setTimeout(() => inputRef.current?.select(), 80);
  };

  const applySettings = (e?: React.FormEvent | React.MouseEvent) => {
    e?.preventDefault();
    const mins = Math.max(1, Math.min(99, draftMinutes || 1));
    const matchingMode = MODES.find((m) => m.minutes === mins);
    if (matchingMode) setModeId(matchingMode.id);
    const newTotal = mins * 60;
    if (newTotal !== totalSeconds) {
      setTotalSeconds(newTotal);
      setCount(newTotal);
      setIsPaused(true);
      setResetTrigger((p) => p + 1);
    }
    setShowSettings(false);
  };

  useEffect(() => {
    if (!showSettings) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        setShowSettings(false);
      }
    };
    window.addEventListener('keydown', handleKeyDown, true);
    return () => window.removeEventListener('keydown', handleKeyDown, true);
  }, [showSettings]);

  const minutes = Math.floor(count / 60);
  const seconds = count % 60;
  const progress = totalSeconds > 0 ? count / totalSeconds : 1;
  const elapsedPct = Math.round((1 - progress) * 100);
  const R = 108;
  const circumference = 2 * Math.PI * R;
  const dashOffset = circumference * (1 - progress);
  const isRunning = !isPaused && count > 0;
  const isDone = count === 0;
  const statusLabel = isDone
    ? 'Session complete'
    : isRunning
    ? 'Focusing'
    : count === totalSeconds
    ? 'Ready'
    : 'Paused';

  const durationMinutes = Math.round(totalSeconds / 60);

  return (
    <div className="relative flex h-full min-h-[380px] flex-col bg-[#0c0f15] font-sans text-slate-100 select-none">
      {/* Header */}
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-white/[0.06] px-5 py-3.5">
        <div className="flex items-center gap-2.5">
          <div className="flex size-8 items-center justify-center rounded-lg bg-white/[0.05] text-[#00df81]">
            <PomodoroIcon size={17} />
          </div>
          <h2 className="text-[15px] font-semibold tracking-[-0.015em] text-white">
            Focus Timer
          </h2>
        </div>

        {/* Mode Segmented Control */}
        <div
          className="order-3 flex w-full items-center justify-center sm:order-none sm:w-auto"
          role="tablist"
          aria-label="Timer session mode"
        >
          <div className="inline-flex items-center gap-1 rounded-lg bg-white/[0.04] p-0.5">
            {MODES.map((m) => {
              const active = modeId === m.id;
              return (
                <button
                  key={m.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => handleModeSelect(m.id, m.minutes)}
                  className={`rounded-md px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer whitespace-nowrap ${
                    active
                      ? 'bg-white/[0.1] text-white'
                      : 'text-slate-400 hover:text-slate-200'
                  }`}
                >
                  {m.label}
                </button>
              );
            })}
          </div>
        </div>

        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={openSettings}
            title="Custom duration"
            aria-label="Timer settings"
            className="flex size-8 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-white/[0.07] hover:text-white cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#00df81]"
          >
            <SlidersHorizontal className="size-4" />
          </button>
          <button
            type="button"
            onClick={onClose}
            title="Close focus timer"
            aria-label="Close focus timer"
            className="flex size-8 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-white/[0.07] hover:text-white cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#00df81]"
          >
            <X className="size-4" />
          </button>
        </div>
      </header>

      {/* Main Stage */}
      <div className="flex flex-1 flex-col items-center justify-center px-6 py-6">
        {/* Ring */}
        <div className="relative flex items-center justify-center">
          <svg
            className="h-[min(62vw,252px)] w-[min(62vw,252px)]"
            viewBox="0 0 252 252"
            aria-hidden="true"
          >
            {/* Base Track */}
            <circle
              cx="126"
              cy="126"
              r={R}
              fill="none"
              strokeWidth="4"
              stroke="rgba(255, 255, 255, 0.06)"
            />

            {/* Subtle 12-hour dial marks */}
            {Array.from({ length: 12 }, (_, i) => {
              const angle = (i * 30 - 90) * (Math.PI / 180);
              const inner = R - 8;
              const outer = R - 4;
              return (
                <line
                  key={i}
                  x1={126 + inner * Math.cos(angle)}
                  y1={126 + inner * Math.sin(angle)}
                  x2={126 + outer * Math.cos(angle)}
                  y2={126 + outer * Math.sin(angle)}
                  stroke="rgba(255, 255, 255, 0.1)"
                  strokeWidth="1.25"
                  strokeLinecap="round"
                />
              );
            })}

            {/* Progress Arc */}
            <circle
              cx="126"
              cy="126"
              r={R}
              fill="none"
              strokeWidth="4"
              stroke={isDone ? '#f59e0b' : '#00df81'}
              strokeLinecap="round"
              strokeDasharray={circumference}
              strokeDashoffset={dashOffset}
              style={{
                transform: 'rotate(-90deg)',
                transformOrigin: '126px 126px',
                transition: 'stroke-dashoffset 0.8s linear, stroke 0.25s ease',
              }}
            />
          </svg>

          {/* Center Readout */}
          <div className="absolute inset-0 flex flex-col items-center justify-center">
            <div
              className="flex items-baseline font-sans text-[clamp(2.5rem,7vw,3.5rem)] font-bold tracking-[-0.04em] text-white tabular-nums leading-none"
              aria-label={`${minutes} minutes ${seconds} seconds remaining`}
            >
              <NumberFlow value={minutes} />
              <span className="mx-0.5 text-slate-500">:</span>
              <NumberFlow value={seconds} format={{ minimumIntegerDigits: 2 }} />
            </div>
            <span
              className={`mt-2 text-xs font-medium transition-colors ${
                isDone
                  ? 'text-amber-400'
                  : isRunning
                  ? 'text-[#00df81]'
                  : 'text-slate-400'
              }`}
            >
              {statusLabel}
            </span>
          </div>
        </div>

        {/* Cohesive Control Bar */}
        <div className="mt-7 inline-flex items-center gap-1.5 rounded-2xl bg-white/[0.04] p-1.5">
          <button
            type="button"
            onClick={handleReset}
            aria-label="Reset timer"
            title="Reset"
            disabled={count === totalSeconds && isPaused}
            className="flex h-10 w-10 items-center justify-center rounded-xl text-slate-300 transition-colors hover:bg-white/[0.08] hover:text-white disabled:opacity-35 disabled:cursor-not-allowed cursor-pointer active:scale-[0.97]"
          >
            <RotateCcw className="size-4" />
          </button>

          <button
            type="button"
            onClick={() => {
              if (isDone) {
                setCount(totalSeconds);
                setIsPaused(false);
              } else {
                setIsPaused((p) => !p);
              }
            }}
            aria-label={isRunning ? 'Pause timer' : 'Start timer'}
            className="inline-flex h-10 min-w-[112px] items-center justify-center gap-2 rounded-xl bg-[#00df81] px-5 text-xs font-semibold text-[#05180d] transition-all hover:bg-[#19e891] active:scale-[0.98] cursor-pointer"
          >
            {isRunning ? (
              <>
                <Pause className="size-3.5 fill-current" />
                <span>Pause</span>
              </>
            ) : (
              <>
                <Play className="size-3.5 fill-current" />
                <span>{count < totalSeconds && !isDone ? 'Resume' : 'Start'}</span>
              </>
            )}
          </button>

          <button
            type="button"
            onClick={openSettings}
            aria-label="Adjust timer duration"
            title="Adjust duration"
            className="inline-flex h-10 items-center gap-1.5 rounded-xl px-3 font-mono text-xs font-medium text-slate-300 tabular-nums transition-colors hover:bg-white/[0.08] hover:text-white cursor-pointer active:scale-[0.97]"
          >
            <span>{durationMinutes}m</span>
          </button>
        </div>

        {/* Clean Session Info Hierarchy */}
        <div className="mt-6 flex items-center gap-6 text-center">
          <div>
            <div className="text-[11px] text-slate-500">Duration</div>
            <div className="mt-0.5 font-mono text-xs font-semibold text-slate-200 tabular-nums">
              {durationMinutes}m
            </div>
          </div>
          <div className="h-5 w-px bg-white/[0.07]" aria-hidden="true" />
          <div>
            <div className="text-[11px] text-slate-500">Elapsed</div>
            <div className="mt-0.5 font-mono text-xs font-semibold text-[#00df81] tabular-nums">
              {elapsedPct}%
            </div>
          </div>
          <div className="h-5 w-px bg-white/[0.07]" aria-hidden="true" />
          <div>
            <div className="text-[11px] text-slate-500">Remaining</div>
            <div className="mt-0.5 font-mono text-xs font-semibold text-slate-200 tabular-nums">
              {minutes}m {String(seconds).padStart(2, '0')}s
            </div>
          </div>
        </div>
      </div>

      {/* Settings Dialog */}
      <AnimatePresence>
        {showSettings && (
          <>
            <motion.div
              className="fixed inset-0 z-40 bg-black/60 backdrop-blur-sm"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              onClick={() => setShowSettings(false)}
            />
            <motion.form
              onSubmit={applySettings}
              className="fixed left-1/2 top-1/2 z-50 w-[min(90vw,320px)] -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-white/[0.1] bg-[#111620] p-5 shadow-2xl"
              initial={{ opacity: 0, scale: 0.96 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={{ opacity: 0, scale: 0.96 }}
              transition={{ duration: 0.16, ease: [0.16, 1, 0.3, 1] }}
              onClick={(e) => e.stopPropagation()}
            >
              <div className="mb-4 flex items-center justify-between">
                <h3 className="text-sm font-semibold text-white">Timer settings</h3>
                <button
                  type="button"
                  onClick={() => setShowSettings(false)}
                  aria-label="Close timer settings"
                  className="flex size-7 items-center justify-center rounded-lg text-slate-400 hover:bg-white/[0.07] hover:text-white cursor-pointer"
                >
                  <X className="size-3.5" />
                </button>
              </div>

              <label className="block text-xs font-medium text-slate-400" htmlFor="pomodoro-duration-input">
                Duration (minutes)
              </label>
              <input
                id="pomodoro-duration-input"
                ref={inputRef}
                type="number"
                min={1}
                max={99}
                value={draftMinutes}
                onChange={(e) => setDraftMinutes(parseInt(e.target.value, 10) || 1)}
                className="mt-1.5 w-full rounded-xl border border-white/[0.1] bg-black/35 px-3 py-2 text-center font-mono text-2xl font-bold text-white tabular-nums outline-none focus:border-[#00df81]"
              />

              <div className="mt-2.5 grid grid-cols-5 gap-1.5">
                {[5, 15, 25, 45, 60].map((m) => (
                  <button
                    key={m}
                    type="button"
                    onClick={() => setDraftMinutes(m)}
                    className={`rounded-lg py-1.5 font-mono text-xs font-medium transition-colors cursor-pointer ${
                      draftMinutes === m
                        ? 'bg-[#00df81]/15 text-[#00df81] ring-1 ring-[#00df81]/40'
                        : 'bg-white/[0.04] text-slate-400 hover:bg-white/[0.08] hover:text-slate-200'
                    }`}
                  >
                    {m}m
                  </button>
                ))}
              </div>

              <div className="mt-4 space-y-1">
                {MODES.map((m) => {
                  const selected = draftMinutes === m.minutes;
                  return (
                    <button
                      key={m.id}
                      type="button"
                      onClick={() => setDraftMinutes(m.minutes)}
                      className={`flex w-full items-center justify-between rounded-lg px-3 py-2 text-xs transition-colors cursor-pointer ${
                        selected
                          ? 'bg-white/[0.08] text-white'
                          : 'text-slate-400 hover:bg-white/[0.04] hover:text-slate-200'
                      }`}
                    >
                      <span className="font-medium">{m.label}</span>
                      <span className="flex items-center gap-1.5 font-mono text-[11px] text-slate-400">
                        {m.minutes}m
                        {selected && <Check className="size-3 text-[#00df81]" />}
                      </span>
                    </button>
                  );
                })}
              </div>

              <button
                type="submit"
                className="mt-5 flex w-full items-center justify-center gap-1.5 rounded-xl bg-[#00df81] py-2.5 text-xs font-semibold text-[#05180d] transition-colors hover:bg-[#19e891] cursor-pointer"
              >
                <Check className="size-3.5" strokeWidth={2.5} />
                Apply
              </button>
            </motion.form>
          </>
        )}
      </AnimatePresence>
    </div>
  );
}
