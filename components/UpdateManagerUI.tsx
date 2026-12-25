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
  getAppSettings,
  installDownloadedUpdate,
  openExternalUrl,
  type UpdateCheckResult,
  type UpdateProgressEvent,
} from '@/lib/desktop-settings';

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function UpdateManagerUI() {
  const [updateInfo, setUpdateInfo] = useState<UpdateCheckResult | null>(null);
  const [progress, setProgress] = useState<UpdateProgressEvent | null>(null);
  const [visible, setVisible] = useState(false);
  const [showNotes, setShowNotes] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [installing, setInstalling] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeWorkflowsWarning, setActiveWorkflowsWarning] = useState<string | null>(null);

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

  if (!visible || !updateInfo?.available || !updateInfo.version) return null;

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
            'Active AI workflows are currently running. Confirm to stop them and install.',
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

  return (
    <AnimatePresence>
      <motion.aside
        initial={{ opacity: 0, y: 18, scale: 0.96 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        exit={{ opacity: 0, y: 12, scale: 0.96 }}
        transition={{ type: 'spring', stiffness: 360, damping: 28 }}
        aria-live="polite"
        className="fixed bottom-5 right-5 z-[1150] w-[min(92vw,390px)] rounded-2xl border border-white/[0.12] bg-[#0b0f17]/95 p-4 text-slate-100 shadow-[0_24px_70px_rgba(0,0,0,0.85)] backdrop-blur-xl"
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-start gap-2.5">
            <div className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-lg border border-[#00df81]/30 bg-[#00df81]/10 text-[#00df81]">
              {isDownloaded ? (
                <CheckCircle2 className="size-4" />
              ) : (
                <Download className="size-4" />
              )}
            </div>
            <div>
              <h3 className="text-sm font-semibold text-white">
                {isDownloaded ? 'Update downloaded successfully' : 'PrismSpace Update Available'}
              </h3>
              <p className="mt-0.5 text-xs text-slate-300">
                {isDownloaded
                  ? `Version ${updateInfo.version} is verified and ready to install.`
                  : `Version ${updateInfo.version} is available (currently using ${updateInfo.currentVersion}).`}
              </p>
              {updateInfo.date && (
                <p className="mt-0.5 font-mono text-[10.5px] text-slate-500">
                  Published {new Date(updateInfo.date).toLocaleDateString()}
                </p>
              )}
            </div>
          </div>

          <button
            type="button"
            onClick={() => setVisible(false)}
            aria-label="Hide update notification"
            className="rounded-lg p-1 text-slate-400 hover:bg-white/[0.08] hover:text-white cursor-pointer"
          >
            <X className="size-3.5" />
          </button>
        </div>

        {/* Release Notes Preview */}
        {showNotes && (
          <div className="mt-3 max-h-36 overflow-y-auto rounded-lg border border-white/[0.07] bg-black/35 p-2.5 text-xs leading-relaxed text-slate-300 whitespace-pre-wrap">
            {updateInfo.body?.trim() || 'No release notes provided for this release.'}
          </div>
        )}

        {/* Download / Verification Progress */}
        {(downloading || progress?.phase === 'downloading' || progress?.phase === 'verifying') && (
          <div className="mt-3 space-y-1.5">
            <div className="flex items-center justify-between text-[11px] text-slate-300">
              <span>
                {progress?.phase === 'verifying'
                  ? 'Verifying signature…'
                  : 'Downloading signed update…'}
              </span>
              <span className="font-mono tabular-nums">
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
          <div className="mt-3 space-y-2 rounded-lg border border-amber-500/30 bg-amber-500/10 p-2.5 text-xs text-amber-200">
            <div className="flex items-start gap-2">
              <AlertTriangle className="mt-0.5 size-3.5 shrink-0" />
              <span>{activeWorkflowsWarning}</span>
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setActiveWorkflowsWarning(null)}
                className="rounded-md bg-white/[0.08] px-2.5 py-1 text-[11px] text-white hover:bg-white/[0.14] cursor-pointer"
              >
                Keep running
              </button>
              <button
                type="button"
                onClick={() => void handleInstall(true)}
                className="rounded-md bg-amber-400 px-2.5 py-1 text-[11px] font-semibold text-black hover:opacity-90 cursor-pointer"
              >
                Stop &amp; Install
              </button>
            </div>
          </div>
        )}

        {/* Error & Retry / Manual fallback */}
        {error && (
          <div className="mt-3 space-y-2 rounded-lg border border-rose-500/30 bg-rose-500/10 p-2.5 text-xs text-rose-200">
            <p>{error}</p>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => void handleDownload()}
                className="inline-flex items-center gap-1 rounded-md bg-white/[0.1] px-2.5 py-1 text-[11px] text-white hover:bg-white/[0.16] cursor-pointer"
              >
                <RefreshCw className="size-3" />
                Retry
              </button>
              <button
                type="button"
                onClick={() => void openExternalUrl(updateInfo.releaseUrl)}
                className="inline-flex items-center gap-1 text-[11px] text-[#00df81] hover:underline cursor-pointer"
              >
                Download manually
                <ExternalLink className="size-3" />
              </button>
            </div>
          </div>
        )}

        {/* Primary Actions */}
        <div className="mt-3.5 flex flex-wrap items-center gap-2">
          {!isDownloaded ? (
            <>
              <button
                type="button"
                disabled={downloading}
                onClick={() => void handleDownload()}
                className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-[#00df81] px-3 py-1.5 text-xs font-semibold text-[#06190e] hover:opacity-90 cursor-pointer disabled:opacity-50"
              >
                <Download className="size-3.5" />
                {downloading ? 'Downloading…' : 'Download Update'}
              </button>
              <button
                type="button"
                onClick={() => setShowNotes((v) => !v)}
                className="rounded-lg border border-white/[0.1] bg-white/[0.04] px-2.5 py-1.5 text-xs text-slate-200 hover:bg-white/[0.08] cursor-pointer"
              >
                {showNotes ? 'Hide Notes' : 'Release Notes'}
              </button>
              <button
                type="button"
                onClick={() => void handleDismiss()}
                className="rounded-lg px-2.5 py-1.5 text-xs text-slate-400 hover:text-white cursor-pointer"
              >
                Remind Me Later
              </button>
            </>
          ) : (
            <>
              <button
                type="button"
                disabled={installing}
                onClick={() => void handleInstall(false)}
                className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg bg-[#00df81] px-3 py-1.5 text-xs font-semibold text-[#06190e] hover:opacity-90 cursor-pointer disabled:opacity-50"
              >
                <RotateCcw className="size-3.5" />
                {installing ? 'Installing…' : 'Restart and Install'}
              </button>
              <button
                type="button"
                disabled={installing}
                onClick={() => setVisible(false)}
                className="rounded-lg border border-white/[0.1] bg-white/[0.04] px-3 py-1.5 text-xs text-slate-200 hover:bg-white/[0.08] cursor-pointer"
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
