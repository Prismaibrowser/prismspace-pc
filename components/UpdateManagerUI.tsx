/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import { useEffect, useState } from 'react';
import { isTauri } from '@tauri-apps/api/core';
import { listen } from '@tauri-apps/api/event';
import { motion, AnimatePresence } from 'motion/react';
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  ExternalLink,
  RefreshCw,
  RotateCcw,
  X,
} from 'lucide-react';
import {
  dismissUpdateVersion,
  downloadAppUpdate,
  formatReleaseDate,
  getAppSettings,
  installDownloadedUpdate,
  openExternalUrl,
  type UpdateCheckResult,
  type UpdateProgressEvent,
} from '@/lib/desktop-settings';
import { ReleaseNotesView } from './ReleaseNotesView';

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function UpdateManagerUI() {
  const [updateInfo, setUpdateInfo] = useState<UpdateCheckResult | null>(null);
  const [progress, setProgress] = useState<UpdateProgressEvent | null>(null);
  const [visible, setVisible] = useState(false);
  const [settingsUpdatesOpen, setSettingsUpdatesOpen] = useState(false);
  const [showNotes, setShowNotes] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [installing, setInstalling] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeWorkflowsWarning, setActiveWorkflowsWarning] = useState<string | null>(null);

  useEffect(() => {
    const onSettingsUpdatesVisible = (evt: Event) => {
      const open = Boolean((evt as CustomEvent<boolean>).detail);
      setSettingsUpdatesOpen(open);
    };
    window.addEventListener('prism:settings-updates-visible', onSettingsUpdatesVisible);
    return () => {
      window.removeEventListener('prism:settings-updates-visible', onSettingsUpdatesVisible);
    };
  }, []);

  useEffect(() => {
    if (!isTauri()) return;

    let unlistenStatus: (() => void) | undefined;
    let unlistenProgress: (() => void) | undefined;

    const setupListeners = async () => {
      unlistenStatus = await listen<UpdateCheckResult>('prismspace-update-status', async (event) => {
        const payload = event.payload;
        if (!payload?.available || !payload.version) return;
        const settings = await getAppSettings().catch(() => null);
        if (settings?.updates.dismissed_version === payload.version && !payload.downloaded) {
          return;
        }
        setUpdateInfo(payload);
        setError(payload.error || null);
        setVisible(true);
      });

      unlistenProgress = await listen<UpdateProgressEvent>(
        'prismspace-update-progress',
        (event) => {
          setProgress(event.payload);
          if (event.payload.phase === 'ready') {
            setDownloading(false);
            setUpdateInfo((prev) => (prev ? { ...prev, downloaded: true } : prev));
          } else if (event.payload.phase === 'downloading' || event.payload.phase === 'verifying') {
            setDownloading(true);
          } else if (event.payload.phase === 'installing') {
            setInstalling(true);
          }
        },
      );
    };

    void setupListeners();
    return () => {
      unlistenStatus?.();
      unlistenProgress?.();
    };
  }, []);

  if (!visible || settingsUpdatesOpen || !updateInfo?.available || !updateInfo.version) return null;

  const handleDownload = async () => {
    setError(null);
    setActiveWorkflowsWarning(null);
    setDownloading(true);
    try {
      const updated = await downloadAppUpdate();
      setUpdateInfo(updated);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Download failed');
    } finally {
      setDownloading(false);
    }
  };

  const handleInstall = async (forceStop = false) => {
    setError(null);
    setInstalling(true);
    try {
      await installDownloadedUpdate(forceStop);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Installation failed';
      if (msg.startsWith('ACTIVE_WORKFLOWS:')) {
        const parts = msg.split(':');
        setActiveWorkflowsWarning(
          parts.slice(2).join(':') ||
            'Active workflows are running. Confirm to stop them and install.',
        );
      } else {
        setError(msg);
      }
      setInstalling(false);
    }
  };

  const handleDismiss = async () => {
    if (updateInfo.version) {
      await dismissUpdateVersion(updateInfo.version).catch(() => {});
    }
    setVisible(false);
  };

  const isDownloaded = Boolean(updateInfo.downloaded || progress?.phase === 'ready');
  const isActivelyDownloading =
    downloading || progress?.phase === 'downloading' || progress?.phase === 'verifying';
  const formattedDate = formatReleaseDate(updateInfo.date);

  return (
    <AnimatePresence>
      <motion.aside
        initial={{ opacity: 0, y: 14, scale: 0.98 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        exit={{ opacity: 0, y: 10, scale: 0.98 }}
        transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}
        aria-live="polite"
        className="fixed bottom-5 right-5 z-[1150] w-[min(92vw,392px)] rounded-2xl border border-white/[0.1] bg-[#10141d]/95 p-4 text-slate-100 shadow-[0_24px_64px_rgba(0,0,0,0.75)] backdrop-blur-xl"
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-start gap-3 min-w-0">
            <div className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg bg-white/[0.05] text-[#00df81]">
              {isDownloaded ? (
                <CheckCircle2 className="size-4" />
              ) : (
                <Download className="size-4" />
              )}
            </div>
            <div className="min-w-0">
              <h3 className="text-[13.5px] font-semibold tracking-[-0.01em] text-white leading-snug">
                {isDownloaded
                  ? `PrismSpace ${updateInfo.version} ready to install`
                  : `PrismSpace ${updateInfo.version} available`}
              </h3>
              <p className="mt-0.5 text-xs text-slate-400">
                {isDownloaded
                  ? 'Verified and ready for restart.'
                  : `Currently on ${updateInfo.currentVersion}${formattedDate ? ` · ${formattedDate}` : ''}`}
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={() => setVisible(false)}
            aria-label="Hide update notification"
            className="flex size-7 shrink-0 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-white/[0.07] hover:text-white cursor-pointer"
          >
            <X className="size-3.5" />
          </button>
        </div>

        {/* Release Notes Preview */}
        {showNotes && (
          <div className="mt-3 max-h-40 overflow-y-auto rounded-xl bg-black/30 p-3">
            <ReleaseNotesView notes={updateInfo.body} />
          </div>
        )}

        {/* Download / Verification Progress */}
        {isActivelyDownloading && (
          <div className="mt-3 space-y-1.5">
            <div className="flex items-center justify-between text-xs text-slate-300">
              <span>
                {progress?.phase === 'verifying'
                  ? 'Verifying signature…'
                  : 'Downloading update…'}
              </span>
              <span className="font-mono text-[11px] text-slate-400 tabular-nums">
                {progress?.percent != null
                  ? `${progress.percent}%`
                  : formatBytes(progress?.downloadedBytes || 0)}
              </span>
            </div>
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-white/[0.08]">
              <div
                className="h-full rounded-full bg-[#00df81] transition-all duration-150"
                style={{ width: `${progress?.percent ?? 15}%` }}
              />
            </div>
          </div>
        )}

        {/* Active Workflows Warning */}
        {activeWorkflowsWarning && (
          <div className="mt-3 space-y-2 rounded-xl border border-amber-500/25 bg-amber-500/10 p-3 text-xs text-amber-200">
            <div className="flex items-start gap-2">
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
              <span>{activeWorkflowsWarning}</span>
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setActiveWorkflowsWarning(null)}
                className="rounded-lg bg-white/[0.08] px-2.5 py-1 text-[11.5px] font-medium text-white hover:bg-white/[0.14] cursor-pointer"
              >
                Keep running
              </button>
              <button
                type="button"
                onClick={() => void handleInstall(true)}
                className="rounded-lg bg-amber-400 px-2.5 py-1 text-[11.5px] font-semibold text-black hover:opacity-90 cursor-pointer"
              >
                Stop &amp; Install
              </button>
            </div>
          </div>
        )}

        {/* Error & Retry / Manual fallback */}
        {error && (
          <div className="mt-3 space-y-2 rounded-xl border border-rose-500/25 bg-rose-500/10 p-3 text-xs text-rose-200">
            <p>{error}</p>
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={() => void handleDownload()}
                className="inline-flex items-center gap-1 rounded-lg bg-white/[0.1] px-2.5 py-1 text-[11.5px] font-medium text-white hover:bg-white/[0.16] cursor-pointer"
              >
                <RefreshCw className="size-3" />
                Retry
              </button>
              <button
                type="button"
                onClick={() => void openExternalUrl(updateInfo.releaseUrl)}
                className="inline-flex items-center gap-1 text-[11.5px] font-medium text-[#00df81] hover:underline cursor-pointer"
              >
                Download manually
                <ExternalLink className="size-3" />
              </button>
            </div>
          </div>
        )}

        {/* Primary Actions */}
        <div className="mt-3.5 flex items-center gap-2">
          {!isDownloaded ? (
            <>
              <button
                type="button"
                disabled={isActivelyDownloading}
                onClick={() => void handleDownload()}
                className="inline-flex h-8 items-center justify-center gap-1.5 rounded-lg bg-[#00df81] px-3 text-xs font-semibold whitespace-nowrap text-[#05180d] transition-colors hover:bg-[#19e891] cursor-pointer disabled:opacity-55 disabled:cursor-not-allowed"
              >
                <Download className="size-3.5 shrink-0" />
                <span>{isActivelyDownloading ? 'Downloading…' : 'Download'}</span>
              </button>
              <button
                type="button"
                onClick={() => setShowNotes((v) => !v)}
                className="inline-flex h-8 items-center rounded-lg bg-white/[0.06] px-2.5 text-xs font-medium whitespace-nowrap text-slate-200 transition-colors hover:bg-white/[0.1] cursor-pointer"
              >
                {showNotes ? 'Hide Notes' : 'Release Notes'}
              </button>
              <button
                type="button"
                onClick={() => void handleDismiss()}
                className="ml-auto inline-flex h-8 items-center rounded-lg px-2 text-xs font-medium whitespace-nowrap text-slate-400 transition-colors hover:text-white cursor-pointer"
              >
                Later
              </button>
            </>
          ) : (
            <>
              <button
                type="button"
                disabled={installing}
                onClick={() => void handleInstall(false)}
                className="inline-flex h-8 flex-1 items-center justify-center gap-1.5 rounded-lg bg-[#00df81] px-3 text-xs font-semibold whitespace-nowrap text-[#05180d] transition-colors hover:bg-[#19e891] cursor-pointer disabled:opacity-55"
              >
                <RotateCcw className="size-3.5 shrink-0" />
                <span>{installing ? 'Installing…' : 'Restart & Install'}</span>
              </button>
              <button
                type="button"
                disabled={installing}
                onClick={() => setVisible(false)}
                className="inline-flex h-8 items-center rounded-lg bg-white/[0.06] px-3 text-xs font-medium whitespace-nowrap text-slate-200 transition-colors hover:bg-white/[0.1] cursor-pointer"
              >
                Later
              </button>
            </>
          )}
        </div>
      </motion.aside>
    </AnimatePresence>
  );
}
