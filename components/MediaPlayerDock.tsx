/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { motion, AnimatePresence } from 'motion/react';
import {
  ExternalLink,
  Film,
  Maximize2,
  Minimize2,
  Music2,
  Pause,
  Play,
  SkipBack,
  SkipForward,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react';
import toast from 'react-hot-toast';
import { openMediaUrl } from '@/lib/desktop-settings';
import {
  fetchMediaEvents,
  processMediaActionEvent,
  resolvePlayableStreamUrl,
  sendMediaControl,
  type MediaActionEvent,
} from '@/lib/media-client';

interface ActiveTrack {
  title: string;
  mediaType: 'audio' | 'video' | 'embed';
  resolvedUrl: string;
  externalUrl?: string;
  sourceLabel?: string;
}

function formatTime(secs: number): string {
  if (!Number.isFinite(secs) || secs < 0) return '0:00';
  const total = Math.floor(secs);
  const m = Math.floor(total / 60);
  const s = total % 60;
  return `${m}:${String(s).padStart(2, '0')}`;
}

export function MediaPlayerDock() {
  const [track, setTrack] = useState<ActiveTrack | null>(null);
  const [playing, setPlaying] = useState(false);
  const [muted, setMuted] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [minimized, setMinimized] = useState(false);
  const [expandedVideo, setExpandedVideo] = useState(false);
  const [playbackError, setPlaybackError] = useState<string | null>(null);

  const audioRef = useRef<HTMLAudioElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const lastSeqRef = useRef<number>(0);
  const initializedSeqRef = useRef(false);

  const activeElement = useCallback((): HTMLMediaElement | null => {
    if (!track) return null;
    if (track.mediaType === 'audio') return audioRef.current;
    if (track.mediaType === 'video') return videoRef.current;
    return null;
  }, [track]);

  const applyControlCommand = useCallback(
    async (command: string) => {
      const el = activeElement();
      if (el) {
        switch (command) {
          case 'play':
            await el.play().catch(() => {});
            setPlaying(true);
            return;
          case 'pause':
            el.pause();
            setPlaying(false);
            return;
          case 'play_pause':
            if (el.paused) {
              await el.play().catch(() => {});
              setPlaying(true);
            } else {
              el.pause();
              setPlaying(false);
            }
            return;
          case 'stop':
            el.pause();
            el.currentTime = 0;
            setPlaying(false);
            return;
          case 'mute':
            el.muted = !el.muted;
            setMuted(el.muted);
            return;
          case 'volume_up':
            el.volume = Math.min(1, el.volume + 0.1);
            return;
          case 'volume_down':
            el.volume = Math.max(0, el.volume - 0.1);
            return;
          case 'previous':
            el.currentTime = 0;
            return;
          default:
            break;
        }
      }
      // Fall back to OS media keys when requested or no in-app element controls it
      if (command === 'next' || command === 'previous') {
        try {
          const res = await sendMediaControl(command, 'os');
          if (!res.ok && res.os_result?.message) {
            toast(res.os_result.message);
          }
        } catch {
          // ignore
        }
      }
    },
    [activeElement],
  );

  // Load new track when event arrives
  const handleMediaEvent = useCallback(
    async (ev: MediaActionEvent) => {
      if (ev.action === 'control' && ev.command) {
        await applyControlCommand(ev.command);
        return;
      }

      if (ev.action === 'play' && ev.stream_url) {
        setPlaybackError(null);
        setCurrentTime(0);
        setDuration(0);
        setMinimized(false);
        const resolvedUrl = await resolvePlayableStreamUrl(ev.stream_url);
        const detectedType: ActiveTrack['mediaType'] =
          ev.media_type === 'video' || ev.media_type === 'embed' ? ev.media_type : 'audio';
        setTrack({
          title: ev.title || 'Media',
          mediaType: detectedType,
          resolvedUrl,
          externalUrl: ev.external_url || ev.url,
          sourceLabel: ev.source_label,
        });
        setPlaying(true);
      }
    },
    [applyControlCommand],
  );

  useEffect(() => {
    const onLocalMedia = (evt: Event) => {
      const detail = (evt as CustomEvent<MediaActionEvent>).detail;
      if (detail) void handleMediaEvent(detail);
    };
    window.addEventListener('prism:media-event', onLocalMedia);
    return () => {
      window.removeEventListener('prism:media-event', onLocalMedia);
    };
  }, [handleMediaEvent]);

  // Poll backend media event queue cleanly for background agent play_media / open_in_browser tool calls
  useEffect(() => {
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const tick = async () => {
      if (!alive) return;
      if (typeof document === 'undefined' || !document.hidden) {
        try {
          const data = await fetchMediaEvents(lastSeqRef.current);
          if (!initializedSeqRef.current) {
            // Skip stale historical events from before UI mounted; process only fresh events going forward.
            initializedSeqRef.current = true;
            lastSeqRef.current = data.latest_seq || 0;
          } else if (data.events && data.events.length > 0) {
            lastSeqRef.current = data.latest_seq;
            for (const ev of data.events) {
              await processMediaActionEvent(ev);
            }
          }
        } catch {
          // Backend might still be warming up; keep quiet.
        }
      }
      if (alive) {
        timer = setTimeout(() => void tick(), 1800);
      }
    };

    void tick();
    return () => {
      alive = false;
      if (timer) clearTimeout(timer);
    };
  }, []);

  const handleOpenInBrowser = async () => {
    if (!track?.externalUrl) return;
    const el = activeElement();
    if (el) {
      el.pause();
      setPlaying(false);
    }
    try {
      await openMediaUrl(track.externalUrl);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Could not open URL in browser');
    }
  };

  const handleOsTransport = async (cmd: 'previous' | 'play_pause' | 'next') => {
    if (track && track.mediaType !== 'embed' && cmd === 'play_pause') {
      await applyControlCommand('play_pause');
      return;
    }
    try {
      const res = await sendMediaControl(cmd, 'os');
      if (res.os_result && res.os_result.ok === false && res.os_result.message) {
        toast(res.os_result.message);
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'OS media command failed');
    }
  };

  const handleClose = () => {
    const el = activeElement();
    if (el) {
      el.pause();
      el.src = '';
    }
    setPlaying(false);
    setTrack(null);
    setPlaybackError(null);
  };

  return (
    <AnimatePresence>
      {track && (
        <motion.aside
          initial={{ opacity: 0, y: 12, scale: 0.98 }}
          animate={{ opacity: 1, y: 0, scale: 1 }}
          exit={{ opacity: 0, y: 10, scale: 0.98 }}
          transition={{ duration: 0.18, ease: [0.16, 1, 0.3, 1] }}
          aria-label="PrismSpace Media Player"
          className={`fixed bottom-20 right-4 z-[1300] overflow-hidden rounded-2xl border border-white/[0.1] bg-[#0c0f15]/95 text-slate-100 shadow-[0_24px_64px_rgba(0,0,0,0.8)] backdrop-blur-xl sm:bottom-[92px] sm:right-[30px] ${
            track.mediaType === 'audio' || minimized
              ? 'w-[min(92vw,360px)]'
              : expandedVideo
              ? 'w-[min(94vw,720px)]'
              : 'w-[min(92vw,460px)]'
          }`}
        >
          {/* Header */}
          <div className="flex items-center justify-between gap-2.5 px-3.5 py-2.5 border-b border-white/[0.06]">
            <div className="flex items-center gap-2 min-w-0">
              <div className="flex size-7 shrink-0 items-center justify-center rounded-lg bg-white/[0.05] text-[#00df81]">
                {track.mediaType === 'audio' ? (
                  <Music2 className="size-3.5" />
                ) : (
                  <Film className="size-3.5" />
                )}
              </div>
              <div className="min-w-0">
                <div className="truncate text-xs font-semibold text-white">{track.title}</div>
                {track.sourceLabel && (
                  <div className="text-[10.5px] text-slate-400">{track.sourceLabel}</div>
                )}
              </div>
            </div>

            <div className="flex items-center gap-1 shrink-0">
              {track.externalUrl && (
                <button
                  type="button"
                  onClick={() => void handleOpenInBrowser()}
                  title="Open in default system browser"
                  className="inline-flex h-7 items-center gap-1 rounded-lg bg-white/[0.05] px-2 text-[11px] font-medium text-slate-200 transition-colors hover:bg-white/[0.1] hover:text-[#00df81] cursor-pointer"
                >
                  <ExternalLink className="size-3" />
                  <span className="hidden sm:inline">Browser</span>
                </button>
              )}
              {track.mediaType !== 'audio' && !minimized && (
                <button
                  type="button"
                  onClick={() => setExpandedVideo((v) => !v)}
                  title={expandedVideo ? 'Compact size' : 'Expand player'}
                  aria-label={expandedVideo ? 'Compact size' : 'Expand player'}
                  className="flex size-7 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-white/[0.07] hover:text-white cursor-pointer"
                >
                  {expandedVideo ? <Minimize2 className="size-3.5" /> : <Maximize2 className="size-3.5" />}
                </button>
              )}
              <button
                type="button"
                onClick={() => setMinimized((m) => !m)}
                title={minimized ? 'Restore player' : 'Minimize player'}
                aria-label={minimized ? 'Restore player' : 'Minimize player'}
                className="flex size-7 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-white/[0.07] hover:text-white cursor-pointer"
              >
                <span className="text-xs leading-none">{minimized ? '▢' : '–'}</span>
              </button>
              <button
                type="button"
                onClick={handleClose}
                title="Close media player"
                aria-label="Close media player"
                className="flex size-7 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-white/[0.07] hover:text-white cursor-pointer"
              >
                <X className="size-3.5" />
              </button>
            </div>
          </div>

          {/* Media Surface */}
          {track.mediaType === 'audio' && (
            <audio
              ref={audioRef}
              src={track.resolvedUrl}
              autoPlay
              onPlay={() => setPlaying(true)}
              onPause={() => setPlaying(false)}
              onEnded={() => setPlaying(false)}
              onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
              onLoadedMetadata={(e) => setDuration(e.currentTarget.duration || 0)}
              onError={() => {
                setPlaying(false);
                setPlaybackError(
                  track.externalUrl
                    ? 'In-app audio stream blocked or unsupported codec. Try opening in your browser.'
                    : 'Could not decode this audio file in WebView.',
                );
              }}
            />
          )}

          {track.mediaType === 'video' && !minimized && (
            <div className="bg-black">
              <video
                ref={videoRef}
                src={track.resolvedUrl}
                controls
                autoPlay
                playsInline
                onPlay={() => setPlaying(true)}
                onPause={() => setPlaying(false)}
                onEnded={() => setPlaying(false)}
                onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
                onLoadedMetadata={(e) => setDuration(e.currentTarget.duration || 0)}
                onError={() => {
                  setPlaying(false);
                  setPlaybackError(
                    track.externalUrl
                      ? 'Video codec or stream could not play in-app. Open in system browser instead.'
                      : 'Video codec could not be decoded in-app.',
                  );
                }}
                className="block max-h-[60vh] w-full bg-black object-contain"
              />
            </div>
          )}

          {track.mediaType === 'embed' && !minimized && (
            <div className="aspect-video w-full bg-black">
              <iframe
                src={track.resolvedUrl}
                title={track.title}
                className="h-full w-full border-0"
                allow="autoplay; fullscreen"
              />
            </div>
          )}

          {playbackError && (
            <div className="flex items-center justify-between gap-2 border-t border-rose-500/20 bg-rose-500/10 px-3.5 py-2 text-[11.5px] text-rose-200">
              <span>{playbackError}</span>
              {track.externalUrl && (
                <button
                  type="button"
                  onClick={() => void handleOpenInBrowser()}
                  className="shrink-0 rounded-md bg-white/10 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-white/20 cursor-pointer"
                >
                  Open in Browser
                </button>
              )}
            </div>
          )}

          {/* Compact Audio / Transport Controls */}
          {(track.mediaType === 'audio' || minimized) && (
            <div className="px-3.5 py-3 space-y-2.5">
              {track.mediaType !== 'embed' && (
                <div className="flex items-center gap-2.5">
                  <span className="w-9 font-mono text-[10.5px] text-slate-400 tabular-nums">
                    {formatTime(currentTime)}
                  </span>
                  <input
                    type="range"
                    min={0}
                    max={duration > 0 ? duration : 100}
                    value={duration > 0 ? Math.min(currentTime, duration) : 0}
                    disabled={duration <= 0}
                    onChange={(e) => {
                      const next = Number(e.target.value);
                      const el = activeElement();
                      if (el) el.currentTime = next;
                      setCurrentTime(next);
                    }}
                    aria-label="Seek media position"
                    className="h-1 flex-1 accent-[#00df81] cursor-pointer disabled:opacity-40"
                  />
                  <span className="w-9 text-right font-mono text-[10.5px] text-slate-400 tabular-nums">
                    {formatTime(duration)}
                  </span>
                </div>
              )}

              <div className="flex items-center justify-between">
                <button
                  type="button"
                  onClick={() => {
                    const el = activeElement();
                    if (!el) return;
                    el.muted = !el.muted;
                    setMuted(el.muted);
                  }}
                  disabled={track.mediaType === 'embed'}
                  aria-label={muted ? 'Unmute' : 'Mute'}
                  className="flex size-8 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-white/[0.06] hover:text-white disabled:opacity-35 cursor-pointer"
                >
                  {muted ? <VolumeX className="size-4" /> : <Volume2 className="size-4" />}
                </button>

                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => void handleOsTransport('previous')}
                    title="Previous track / restart"
                    aria-label="Previous track"
                    className="flex size-8 items-center justify-center rounded-lg text-slate-300 transition-colors hover:bg-white/[0.07] hover:text-white cursor-pointer"
                  >
                    <SkipBack className="size-4" />
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleOsTransport('play_pause')}
                    title={playing ? 'Pause' : 'Play'}
                    aria-label={playing ? 'Pause' : 'Play'}
                    className="flex size-9 items-center justify-center rounded-xl bg-[#00df81] text-[#05180d] transition-colors hover:bg-[#19e891] cursor-pointer"
                  >
                    {playing ? (
                      <Pause className="size-4 fill-current" />
                    ) : (
                      <Play className="size-4 fill-current" />
                    )}
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleOsTransport('next')}
                    title="Next track (OS media)"
                    aria-label="Next track"
                    className="flex size-8 items-center justify-center rounded-lg text-slate-300 transition-colors hover:bg-white/[0.07] hover:text-white cursor-pointer"
                  >
                    <SkipForward className="size-4" />
                  </button>
                </div>

                <span className="text-[10.5px] text-slate-500">
                  {track.externalUrl ? 'In-App / Web' : 'In-App'}
                </span>
              </div>
            </div>
          )}
        </motion.aside>
      )}
    </AnimatePresence>
  );
}
