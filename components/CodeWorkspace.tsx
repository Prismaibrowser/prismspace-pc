/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import {
  ChevronRight,
  Code2,
  Download,
  FileCode2,
  GitBranch,
  Play,
  Plus,
  RotateCcw,
  Send,
  TerminalSquare,
  X,
} from 'lucide-react';
import { runCodeWorkspace, type AgentWorkspaceState, type SwarmAttachment } from '@/lib/agent-swarm-client';
import { cn } from '@/lib/utils';
import { AgentBotAvatar, getAgentDisplayName } from './AgentBotAvatar';
import { SwarmReplyBar } from './SwarmReplyBar';

export interface WorkspaceFile {
  path: string;
  language: string;
  content: string;
  updated_by?: string;
  updated_at?: string;
  action?: 'created' | 'updated';
}

interface CodeWorkspaceProps {
  objective: string;
  onObjectiveChange: (value: string) => void;
  onRunMission: () => void;
  onClose?: () => void;
  onOpenSettings?: () => void;
  githubConfigured?: boolean;
  workspaceFiles?: WorkspaceFile[] | null;
  workspaceSyncKey?: number;
  liveWorkspace?: AgentWorkspaceState | null;
  isLiveRun?: boolean;
  onSaveFile?: (path: string, content: string) => void;
  onReply?: (message: string, attachments: SwarmAttachment[]) => Promise<void> | void;
  replyBusy?: boolean;
  onStopRun?: () => void;
  stopBusy?: boolean;
}

const WORKER_DOT_COLORS: Record<string, string> = {
  'Agent-A': '#30d158',
  'Agent-B': '#0a84ff',
  'Agent-C': '#ff9f0a',
  'Agent-D': '#bf5af2',
  User: '#ffd60a',
};

const STARTER_FILES: WorkspaceFile[] = [
  {
    path: 'index.html',
    language: 'html',
    content: `<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <title>Preview</title>
    <style>
      :root { color-scheme: dark; font-family: -apple-system, BlinkMacSystemFont, system-ui, sans-serif; }
      body { min-height: 100vh; display: grid; place-items: center; margin: 0; background: #111318; color: #f5f5f7; }
      main { width: min(88vw, 440px); padding: 28px 32px; border: 1px solid rgba(255,255,255,0.1); border-radius: 18px; background: rgba(255,255,255,0.03); }
      h1 { margin: 0 0 8px; font-size: 20px; font-weight: 600; letter-spacing: -0.02em; }
      p { margin: 0; font-size: 13.5px; line-height: 1.5; color: rgba(245,245,247,0.6); }
    </style>
  </head>
  <body>
    <main>
      <h1>Workspace Preview</h1>
      <p>Edit index.html and press Preview to update.</p>
    </main>
  </body>
</html>`,
  },
  {
    path: 'README.md',
    language: 'markdown',
    content: '# Workspace\n\nEdit files or run a task below.\n',
  },
];

const languageFor = (path: string) => path.split('.').pop() || 'text';

function buildReactPreviewHtml(reactSource: string, cssSource = '', title = 'Preview'): string {
  const cleanedCode = reactSource
    .replace(/^\s*import\s+[\s\S]*?from\s+['"][^'"]+['"];?\s*$/gm, '')
    .replace(/^\s*import\s+['"][^'"]+['"];?\s*$/gm, '')
    .replace(/export\s+default\s+function\s+([A-Za-z0-9_]+)/g, 'function $1')
    .replace(/export\s+default\s+([A-Za-z0-9_]+)\s*;?/g, 'window.__PrismApp = $1;')
    .replace(/export\s+(const|function|class)\s+/g, '$1 ');

  const fnMatch = reactSource.match(/export\s+default\s+function\s+([A-Za-z0-9_]+)/);
  const componentName = fnMatch?.[1] || 'App';
  const mountTarget = cleanedCode.includes('window.__PrismApp') ? 'window.__PrismApp' : componentName;

  return `<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <title>${title}</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <script crossorigin src="https://unpkg.com/react@18/umd/react.production.min.js"></script>
    <script crossorigin src="https://unpkg.com/react-dom@18/umd/react-dom.production.min.js"></script>
    <script src="https://unpkg.com/@babel/standalone/babel.min.js"></script>
    <style>${cssSource}</style>
  </head>
  <body class="bg-white text-slate-900 antialiased">
    <div id="root"></div>
    <script type="text/babel">
      const { useState, useEffect, useMemo, useRef, useCallback } = React;
      ${cleanedCode}
      const RootComp = typeof ${mountTarget} !== 'undefined' ? ${mountTarget} : (() => null);
      ReactDOM.createRoot(document.getElementById('root')).render(<RootComp />);
    </script>
  </body>
</html>`;
}

/**
 * Extract fenced code blocks with optional filepath annotations from agent output,
 * synthesizing a runnable `index.html` preview wrapper for React TSX/JSX outputs when needed.
 */
export function extractWorkspaceFilesFromMarkdown(markdown: string): WorkspaceFile[] {
  if (!markdown) return [];

  const fileMap = new Map<string, WorkspaceFile>();

  if (!markdown.includes('```') && /<!--\s*filepath:\s*([A-Za-z0-9_./-]+\.html?)\s*-->/i.test(markdown)) {
    const match = markdown.match(/<!--\s*filepath:\s*([A-Za-z0-9_./-]+\.html?)\s*-->/i);
    if (match) {
      const path = match[1].replace(/^\/+/, '');
      const code = markdown.replace(match[0], '').trim();
      if (code) return [{ path, language: languageFor(path), content: code }];
    }
  }

  if (!markdown.includes('```')) return [];

  // Support both properly closed fences and an unclosed trailing fence from truncated outputs
  const fenceRegex = /```([a-zA-Z0-9_+-]*)\s*\r?\n([\s\S]*?)(?:```|$)/g;
  let match: RegExpExecArray | null;
  let fallbackIndex = 1;

  while ((match = fenceRegex.exec(markdown)) !== null) {
    const lang = (match[1] || 'text').toLowerCase();
    let code = match[2].trim();
    if (!code || (lang === 'json' && /"tool"\s*:/.test(code))) continue;
    if (['bash', 'sh', 'powershell', 'ps1', 'text', 'txt'].includes(lang)) continue;

    let detectedPath: string | null = null;
    const firstLine = code.split(/\r?\n/, 1)[0] || '';
    const commentPathMatch = firstLine.match(
      /^(?:\/\/|#|\/\*|<!--)\s*(?:filepath:\s*)?([A-Za-z0-9_./-]+\.[a-zA-Z0-9]+)\s*(?:\*\/|-->)?\s*$/i,
    );
    if (commentPathMatch) {
      detectedPath = commentPathMatch[1].replace(/^\/+/, '');
      code = code.split(/\r?\n/).slice(1).join('\n').trim();
    } else {
      const before = markdown.slice(Math.max(0, match.index - 140), match.index);
      const prevMatch = before.match(/`([A-Za-z0-9_./-]+\.(?:html|tsx|jsx|ts|js|css))`\s*:?\s*$/i);
      if (prevMatch) {
        detectedPath = prevMatch[1].replace(/^\/+/, '');
      }
    }

    if (!detectedPath) {
      if (lang === 'html') detectedPath = 'index.html';
      else if (lang === 'css') detectedPath = 'src/styles.css';
      else if (lang === 'tsx' || lang === 'jsx') detectedPath = fileMap.has('src/App.tsx') ? `src/Component${fallbackIndex++}.${lang}` : `src/App.${lang}`;
      else if (lang === 'python' || lang === 'py') detectedPath = fileMap.has('main.py') ? `module_${fallbackIndex++}.py` : 'main.py';
      else if (lang === 'c') detectedPath = fileMap.has('main.c') ? `module_${fallbackIndex++}.c` : 'main.c';
      else if (lang === 'cpp' || lang === 'c++' || lang === 'cc') detectedPath = fileMap.has('main.cpp') ? `module_${fallbackIndex++}.cpp` : 'main.cpp';
      else if (lang === 'java') {
        const cls = code.match(/public\s+class\s+([A-Za-z_]\w*)/)?.[1] || 'Main';
        detectedPath = `${cls}.java`;
      } else if (lang === 'ts') detectedPath = `src/script${fallbackIndex++}.ts`;
      else if (lang === 'js' || lang === 'javascript') detectedPath = fileMap.has('index.js') ? `module_${fallbackIndex++}.js` : 'index.js';
      else continue;
    }

    if (!code) continue;
    fileMap.set(detectedPath, {
      path: detectedPath,
      language: languageFor(detectedPath),
      content: code,
    });
  }

  const files = Array.from(fileMap.values());
  if (files.length === 0) return [];

  const hasRunnableHtml = files.some(
    (f) => f.path.endsWith('.html') && (/<html/i.test(f.content) || /<!doctype/i.test(f.content)),
  );
  if (!hasRunnableHtml) {
    const reactEntry = files.find((f) => /\.(tsx|jsx)$/i.test(f.path));
    const cssEntry = files.find((f) => f.path.endsWith('.css'));
    if (reactEntry) {
      files.unshift({
        path: 'index.html',
        language: 'html',
        content: buildReactPreviewHtml(reactEntry.content, cssEntry?.content || ''),
      });
    }
  }

  return files;
}

export function CodeWorkspace({
  objective,
  onObjectiveChange,
  onRunMission,
  onClose,
  onOpenSettings,
  githubConfigured = false,
  workspaceFiles = null,
  workspaceSyncKey = 0,
  liveWorkspace = null,
  isLiveRun = false,
  onSaveFile,
  onReply,
  replyBusy = false,
  onStopRun,
  stopBusy = false,
}: CodeWorkspaceProps) {
  const [files, setFiles] = useState<WorkspaceFile[]>(
    workspaceFiles && workspaceFiles.length > 0 ? workspaceFiles : STARTER_FILES,
  );
  const [activePath, setActivePath] = useState(
    workspaceFiles && workspaceFiles.length > 0 ? workspaceFiles[0].path : 'index.html',
  );
  const [terminalInput, setTerminalInput] = useState('');
  const [terminalLines, setTerminalLines] = useState<string[]>([]);
  const [runningCode, setRunningCode] = useState(false);
  const [stdinText, setStdinText] = useState('');
  const [programOutput, setProgramOutput] = useState<{
    status: 'idle' | 'ok' | 'error';
    language?: string;
    durationMs?: number;
    stdout: string;
    stderr: string;
  }>({ status: 'idle', stdout: '', stderr: '' });
  const [previewNonce, setPreviewNonce] = useState(0);
  const [newFileName, setNewFileName] = useState('');
  const [showNewFile, setShowNewFile] = useState(false);
  const manualFileSelectRef = useRef<string | null>(null);
  const lastLiveSignatureRef = useRef<string>('');
  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const terminalEndRef = useRef<HTMLDivElement | null>(null);
  const userEditedPathsRef = useRef<Set<string>>(new Set());

  // Sync live agent workspace files & active file in real time (coding tasks only)
  useEffect(() => {
    if (!liveWorkspace?.enabled) return;
    if (liveWorkspace.files && liveWorkspace.files.length > 0) {
      const signature = liveWorkspace.files
        .map((f) => `${f.path}:${f.content.length}:${f.updated_at || ''}`)
        .join('|');
      if (signature !== lastLiveSignatureRef.current) {
        lastLiveSignatureRef.current = signature;
        setFiles((prev) => {
          const prevMap = new Map(prev.map((f) => [f.path, f]));
          return liveWorkspace.files.map((lf) => {
            if (userEditedPathsRef.current.has(lf.path) && prevMap.has(lf.path)) {
              return prevMap.get(lf.path)!;
            }
            return {
              path: lf.path,
              language: lf.language,
              content: lf.content,
              updated_by: lf.updated_by,
              updated_at: lf.updated_at,
              action: lf.action,
            };
          });
        });

        const preferred =
          liveWorkspace.files.find((f) => f.path === liveWorkspace.active_file) ||
          liveWorkspace.files.find((f) => f.path === 'index.html') ||
          liveWorkspace.files.find((f) => /\.(py|c|cpp|java|tsx|jsx)$/i.test(f.path)) ||
          liveWorkspace.files[0];
        if (
          preferred &&
          (!manualFileSelectRef.current ||
            manualFileSelectRef.current !== liveWorkspace.run_id)
        ) {
          setActivePath(preferred.path);
        }
        setPreviewNonce((n) => n + 1);
      }
    }
  }, [liveWorkspace]);

  // Auto-scroll live terminal as agents run commands/checks
  useEffect(() => {
    terminalEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [liveWorkspace?.terminal?.length, terminalLines.length]);

  // Reset manual override when switching runs
  useEffect(() => {
    manualFileSelectRef.current = null;
    userEditedPathsRef.current.clear();
    lastLiveSignatureRef.current = '';
  }, [liveWorkspace?.run_id]);

  // Resizable pane dimensions (desktop)
  const [sidebarWidth, setSidebarWidth] = useState(224);
  const [rightPaneWidth, setRightPaneWidth] = useState(380);
  const [previewRatio, setPreviewRatio] = useState(0.58);
  const [activeDrag, setActiveDrag] = useState<'sidebar' | 'right' | 'vertical' | null>(null);
  const rightPaneRef = useRef<HTMLElement | null>(null);
  const dragStartRef = useRef<{
    x: number;
    y: number;
    sidebarWidth: number;
    rightPaneWidth: number;
    previewRatio: number;
    rightPaneHeight: number;
  } | null>(null);

  const startDrag = (kind: 'sidebar' | 'right' | 'vertical', e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    setActiveDrag(kind);
    dragStartRef.current = {
      x: e.clientX,
      y: e.clientY,
      sidebarWidth,
      rightPaneWidth,
      previewRatio,
      rightPaneHeight: rightPaneRef.current?.getBoundingClientRect().height || 500,
    };
  };

  const handleDragMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!activeDrag || !dragStartRef.current) return;
    const start = dragStartRef.current;
    if (activeDrag === 'sidebar') {
      const next = Math.min(420, Math.max(150, start.sidebarWidth + (e.clientX - start.x)));
      setSidebarWidth(next);
    } else if (activeDrag === 'right') {
      const next = Math.min(720, Math.max(240, start.rightPaneWidth - (e.clientX - start.x)));
      setRightPaneWidth(next);
    } else if (activeDrag === 'vertical') {
      const deltaRatio = (e.clientY - start.y) / Math.max(120, start.rightPaneHeight);
      const next = Math.min(0.82, Math.max(0.2, start.previewRatio + deltaRatio));
      setPreviewRatio(next);
    }
  };

  const endDrag = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!activeDrag) return;
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }
    setActiveDrag(null);
    dragStartRef.current = null;
  };

  useEffect(() => {
    if (!workspaceFiles || workspaceFiles.length === 0) return;
    setFiles(workspaceFiles);
    const preferred =
      workspaceFiles.find((f) => /\.(py|c|cpp|java|tsx|jsx)$/i.test(f.path)) ||
      workspaceFiles.find((f) => f.path === 'index.html') ||
      workspaceFiles[0];
    if (preferred) setActivePath(preferred.path);
    setProgramOutput({ status: 'idle', stdout: '', stderr: '' });
    setPreviewNonce((n) => n + 1);
  }, [workspaceFiles, workspaceSyncKey]);

  const activeFile = files.find((file) => file.path === activePath) ?? files[0];
  const isRunnableProgram = /\.(py|js|mjs|c|cpp|cc|cxx|java)$/i.test(activeFile?.path || '');
  const previewDocument = useMemo(() => {
    const htmlFile =
      files.find((file) => file.path === 'index.html') ??
      files.find((file) => /\.html?$/i.test(file.path));
    if (!htmlFile) return '';

    const normalizeLocalRef = (href: string) =>
      href.trim().replace(/^\.\//, '').replace(/^\/+/, '').split(/[?#]/)[0];

    const findWorkspaceAsset = (ref: string) => {
      const clean = normalizeLocalRef(ref);
      const base = clean.split('/').pop();
      return files.find(
        (f) =>
          f.path === clean ||
          f.path.replace(/^\/+/, '') === clean ||
          (base && f.path.split('/').pop() === base),
      );
    };

    const inlinedCssPaths = new Set<string>();
    let doc = htmlFile.content;

    // Inline local <link rel="stylesheet" href="..."> references so iframe srcDoc applies real styles
    doc = doc.replace(/<link\b([^>]*?)>/gi, (tag, attrs) => {
      const hrefMatch = attrs.match(/\bhref\s*=\s*["']([^"']+)["']/i);
      const relMatch = attrs.match(/\brel\s*=\s*["']([^"']+)["']/i);
      const href = hrefMatch?.[1] || '';
      if (!href || /^(?:https?:|data:|\/\/)/i.test(href)) return tag;
      const isCss = /stylesheet/i.test(relMatch?.[1] || '') || /\.css(?:$|[?#])/i.test(href);
      if (!isCss) return tag;
      const asset = findWorkspaceAsset(href);
      if (!asset) return tag;
      inlinedCssPaths.add(asset.path);
      return `<style data-inlined="${asset.path}">\n${asset.content}\n</style>`;
    });

    // Also attach any remaining workspace .css files not explicitly linked yet
    const extraCss = files
      .filter((f) => /\.css$/i.test(f.path) && !inlinedCssPaths.has(f.path))
      .map((f) => `<style data-inlined="${f.path}">\n${f.content}\n</style>`)
      .join('\n');
    if (extraCss) {
      doc = /<\/head>/i.test(doc)
        ? doc.replace(/<\/head>/i, `${extraCss}\n</head>`)
        : `${extraCss}\n${doc}`;
    }

    // Inline local <script src="..."> references so interactivity works inside srcDoc
    doc = doc.replace(/<script\b([^>]*?)><\/script>/gi, (tag, attrs) => {
      const srcMatch = attrs.match(/\bsrc\s*=\s*["']([^"']+)["']/i);
      const src = srcMatch?.[1] || '';
      if (!src || /^(?:https?:|data:|\/\/)/i.test(src)) return tag;
      const asset = findWorkspaceAsset(src);
      if (!asset) return tag;
      return `<script data-inlined="${asset.path}">\n${asset.content}\n</script>`;
    });

    return doc;
  }, [files]);

  const executeProgram = async (explicitCommand?: string) => {
    if (!isRunnableProgram && !explicitCommand) {
      setPreviewNonce((value) => value + 1);
      return;
    }
    setRunningCode(true);
    const labelCmd = explicitCommand || `run ${activeFile.path}`;
    try {
      const res = await runCodeWorkspace({
        files: files.map((f) => ({ path: f.path, content: f.content })),
        entry_file: activeFile?.path,
        stdin: stdinText,
        command: explicitCommand,
      });
      setProgramOutput({
        status: res.ok ? 'ok' : 'error',
        language: res.language,
        durationMs: res.duration_ms,
        stdout: res.stdout || '',
        stderr: res.stderr || '',
      });
      const combinedLines = [
        `$ ${labelCmd} (${res.language} · ${res.duration_ms}ms · exit ${res.exit_code})`,
      ];
      if (res.stdout) combinedLines.push(res.stdout.trimEnd());
      if (res.stderr) combinedLines.push(`[stderr] ${res.stderr.trimEnd()}`);
      setTerminalLines((cur) => [...cur, ...combinedLines]);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Execution failed';
      setProgramOutput({ status: 'error', stdout: '', stderr: msg });
      setTerminalLines((cur) => [...cur, `$ ${labelCmd}`, `[error] ${msg}`]);
    } finally {
      setRunningCode(false);
    }
  };

  const updateActiveFile = (content: string) => {
    userEditedPathsRef.current.add(activePath);
    setFiles((current) => current.map((file) => (file.path === activePath ? { ...file, content } : file)));
    if (onSaveFile && liveWorkspace?.enabled) {
      if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
      const targetPath = activePath;
      saveTimerRef.current = setTimeout(() => {
        userEditedPathsRef.current.delete(targetPath);
        onSaveFile(targetPath, content);
      }, 650);
    }
  };

  const downloadFile = (file: WorkspaceFile) => {
    const blob = new Blob([file.content], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = file.path.split('/').pop() || 'workspace-file.txt';
    anchor.click();
    URL.revokeObjectURL(url);
  };

  const runCommand = async () => {
    const command = terminalInput.trim();
    if (!command || runningCode) return;
    const normalized = command.toLowerCase();
    setTerminalInput('');
    if (normalized === 'clear') {
      setTerminalLines([]);
      return;
    }
    if (normalized === 'ls' || normalized === 'ls -la') {
      setTerminalLines((cur) => [...cur, `$ ${command}`, files.map((file) => file.path).join('  ')]);
      return;
    }
    if (normalized.startsWith('cat ')) {
      const requested = command.slice(4).trim();
      const file = files.find((item) => item.path === requested);
      setTerminalLines((cur) => [...cur, `$ ${command}`, file ? file.content : `${requested}: not found`]);
      return;
    }
    if (
      normalized === 'run' ||
      normalized === 'test' ||
      normalized === 'npm run test' ||
      normalized.startsWith('python') ||
      normalized.startsWith('node ') ||
      normalized.startsWith('gcc') ||
      normalized.startsWith('g++') ||
      normalized.startsWith('java')
    ) {
      if (isRunnableProgram || files.some((f) => /\.(py|js|mjs|c|cpp|cc|java)$/i.test(f.path))) {
        await executeProgram(normalized === 'run' || normalized === 'test' || normalized === 'npm run test' ? undefined : command);
        return;
      }
      setPreviewNonce((v) => v + 1);
      setTerminalLines((cur) => [...cur, `$ ${command}`, 'Preview refreshed']);
      return;
    }
    setTerminalLines((cur) => [...cur, `$ ${command}`, 'Commands: run, test, python, node, gcc, java, ls, cat, clear']);
  };

  const addFile = () => {
    const path = newFileName.trim().replace(/^\/+/, '');
    if (!path || files.some((file) => file.path === path)) return;
    const file = { path, language: languageFor(path), content: '' };
    setFiles((current) => [...current, file]);
    setActivePath(path);
    setNewFileName('');
    setShowNewFile(false);
  };

  const lineCount = activeFile.content.split('\n').length;

  return (
    <div
      className={cn(
        'flex h-full min-h-0 flex-col bg-transparent text-white',
        activeDrag && 'select-none',
      )}
      style={{
        fontFamily: '-apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", system-ui, sans-serif',
      }}
    >
      {/* ── Unified Toolbar ── */}
      <div className="flex shrink-0 items-center justify-between border-b border-white/[0.08] bg-white/[0.02] px-4 py-2 backdrop-blur-xl">
        <div className="flex min-w-0 items-center gap-2">
          <Code2 className="size-4 text-[#30d158]" />
          <span className="truncate text-[13px] font-semibold tracking-[-0.01em] text-white/95">
            Workspace
          </span>
        </div>

        {liveWorkspace?.enabled && liveWorkspace.workers.length > 0 && (
          <div className="hidden min-w-0 flex-1 items-center justify-center gap-1.5 px-3 md:flex overflow-x-auto">
            {liveWorkspace.workers.map((w) => {
              const isActive = ['thinking', 'writing', 'reading', 'running', 'debugging'].includes(w.status);
              return (
                <button
                  key={w.id}
                  type="button"
                  onClick={() => {
                    if (w.active_file) {
                      manualFileSelectRef.current = liveWorkspace.run_id;
                      setActivePath(w.active_file);
                    }
                  }}
                  title={w.active_file ? `${getAgentDisplayName(w.id)} (${w.role}) · ${w.active_file}` : `${getAgentDisplayName(w.id)} (${w.role})`}
                  className={cn(
                    'flex max-w-[210px] flex-shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] transition-colors',
                    isActive
                      ? 'border-white/[0.16] bg-white/[0.08] text-white'
                      : 'border-white/[0.06] bg-white/[0.025] text-white/60 hover:bg-white/[0.06]',
                    w.active_file && 'cursor-pointer',
                  )}
                >
                  <AgentBotAvatar
                    agent={w.id}
                    size={16}
                    state={isActive ? 'working' : 'default'}
                  />
                  <span className="font-medium text-white/90">{getAgentDisplayName(w.id)}</span>
                  <span className="truncate text-white/45">{w.action}</span>
                </button>
              );
            })}
          </div>
        )}

        <div className="flex items-center gap-2">
          {liveWorkspace?.enabled && liveWorkspace.checks_passed !== null && (
            <span
              className={cn(
                'hidden rounded-full px-2 py-0.5 text-[10.5px] font-medium sm:inline-flex',
                liveWorkspace.checks_passed
                  ? 'bg-[#30d158]/15 text-[#30d158]'
                  : 'bg-[#ff453a]/15 text-[#ff6961]',
              )}
            >
              {liveWorkspace.checks_passed ? 'Checks passed' : 'Checks failed'}
            </span>
          )}
          {onClose && (
            <button
              type="button"
              onClick={onClose}
              className="grid size-7 place-items-center rounded-lg border border-white/[0.08] bg-white/[0.04] text-white/50 transition-all hover:bg-white/[0.09] hover:text-white active:scale-95 cursor-pointer"
              aria-label="Close workspace"
            >
              <X className="size-3.5" />
            </button>
          )}
        </div>
      </div>

      {/* ── 3-Pane Resizable Xcode Layout ── */}
      <div
        className="flex min-h-0 flex-1 flex-col lg:flex-row"
        style={
          {
            '--ws-sidebar': `${sidebarWidth}px`,
            '--ws-right': `${rightPaneWidth}px`,
          } as React.CSSProperties
        }
      >
        {/* Left: File Navigator */}
        <aside className="flex min-h-0 flex-shrink-0 flex-col border-b border-white/[0.08] bg-white/[0.015] lg:w-[var(--ws-sidebar)] lg:border-b-0">
          <div className="flex items-center justify-between border-b border-white/[0.07] px-3 py-2">
            <span className="text-xs font-semibold text-white/80">Files</span>
            <button
              type="button"
              onClick={() => setShowNewFile((value) => !value)}
              className="flex size-6 items-center justify-center rounded-md text-white/50 transition-colors hover:bg-white/[0.08] hover:text-white cursor-pointer"
              aria-label="New file"
            >
              <Plus className="size-3.5" />
            </button>
          </div>

          {showNewFile && (
            <div className="border-b border-white/[0.07] p-2">
              <input
                autoFocus
                value={newFileName}
                onChange={(event) => setNewFileName(event.target.value)}
                onKeyDown={(event) => event.key === 'Enter' && addFile()}
                placeholder="src/App.tsx"
                className="w-full rounded-lg bg-white/[0.05] px-2.5 py-1.5 font-mono text-[11px] text-white placeholder:text-white/30 outline-none ring-1 ring-white/[0.1] focus:ring-white/25"
              />
              <button
                type="button"
                onClick={addFile}
                className="mt-1.5 inline-flex items-center gap-0.5 text-[11px] font-medium text-[#30d158] hover:opacity-80 cursor-pointer"
              >
                Create <ChevronRight className="size-3" />
              </button>
            </div>
          )}

          <div className="min-h-0 flex-1 space-y-0.5 overflow-y-auto p-2">
            {liveWorkspace?.enabled && files.length === 0 ? (
              <p className="px-2 py-4 text-center text-[11px] text-white/35">
                {isLiveRun ? 'Waiting for files…' : 'No files created'}
              </p>
            ) : (
              files.map((file) => {
                const isActive = activePath === file.path;
                const authorColor = file.updated_by ? WORKER_DOT_COLORS[file.updated_by] : undefined;
                return (
                  <button
                    key={file.path}
                    type="button"
                    onClick={() => {
                      if (liveWorkspace?.run_id) manualFileSelectRef.current = liveWorkspace.run_id;
                      setActivePath(file.path);
                    }}
                    title={file.updated_by ? `${file.action === 'updated' ? 'Updated' : 'Created'} by ${getAgentDisplayName(file.updated_by)}${file.updated_at ? ` · ${file.updated_at}` : ''}` : file.path}
                    className={cn(
                      'flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs transition-all cursor-pointer active:scale-[0.985]',
                      isActive
                        ? 'bg-white/[0.1] font-medium text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]'
                        : 'text-white/55 hover:bg-white/[0.04] hover:text-white/85',
                    )}
                  >
                    <FileCode2 className={cn('size-3.5 flex-shrink-0', isActive ? 'text-[#30d158]' : 'text-white/40')} />
                    <span className="min-w-0 flex-1 truncate">{file.path}</span>
                    {authorColor && (
                      <span
                        className="size-1.5 flex-shrink-0 rounded-full"
                        style={{ backgroundColor: authorColor }}
                      />
                    )}
                  </button>
                );
              })
            )}
          </div>

          <div className="border-t border-white/[0.07] p-2.5">
            <button
              type="button"
              onClick={onOpenSettings}
              className="flex w-full items-center justify-between rounded-xl border border-white/[0.08] bg-white/[0.03] px-2.5 py-2 text-xs transition-colors hover:bg-white/[0.06] cursor-pointer"
            >
              <span className="flex items-center gap-2 font-medium text-white/85">
                <GitBranch className="size-3.5 text-white/55" />
                GitHub
              </span>
              <span className={cn('flex items-center gap-1.5 text-[11px]', githubConfigured ? 'text-[#30d158]' : 'text-white/45')}>
                <span className={cn('size-1.5 rounded-full', githubConfigured ? 'bg-[#30d158]' : 'bg-white/30')} />
                {githubConfigured ? 'Connected' : 'Connect'}
              </span>
            </button>
          </div>
        </aside>

        {/* Horizontal Resize Handle: Files <-> Editor */}
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize files sidebar"
          onPointerDown={(e) => startDrag('sidebar', e)}
          onPointerMove={handleDragMove}
          onPointerUp={endDrag}
          onPointerCancel={endDrag}
          onDoubleClick={() => setSidebarWidth(224)}
          className="group relative hidden w-px flex-shrink-0 cursor-col-resize bg-white/[0.08] lg:block"
        >
          <div
            className={cn(
              'absolute inset-y-0 -left-[3px] -right-[3px] z-10 transition-colors',
              activeDrag === 'sidebar'
                ? 'bg-[#30d158]/50'
                : 'group-hover:bg-white/20',
            )}
          />
        </div>

        {/* Center: Editor */}
        <section className="flex min-h-0 min-w-0 flex-1 flex-col border-b border-white/[0.08] lg:border-b-0">
          <div className="flex shrink-0 items-center justify-between border-b border-white/[0.07] bg-white/[0.015] px-3.5 py-2">
            <div className="flex min-w-0 items-center gap-2 text-xs">
              <span className="truncate font-medium text-white/90">{activeFile.path}</span>
              <span className="text-white/30">·</span>
              <span className="text-[11px] text-white/45">{activeFile.language}</span>
            </div>
            <button
              type="button"
              onClick={() => downloadFile(activeFile)}
              className="inline-flex items-center gap-1.5 rounded-lg px-2 py-1 text-[11px] font-medium text-white/60 transition-colors hover:bg-white/[0.07] hover:text-white cursor-pointer"
              title="Download file"
            >
              <Download className="size-3.5" />
              Download
            </button>
          </div>

          <textarea
            value={activeFile.content}
            onChange={(event) => updateActiveFile(event.target.value)}
            spellCheck={false}
            className="min-h-[280px] flex-1 resize-none bg-[#0d1016] p-4 font-mono text-[12.5px] leading-[1.65] text-white/90 outline-none selection:bg-[#30d158]/25"
            aria-label={`Edit ${activeFile.path}`}
          />

          <div className="flex shrink-0 items-center justify-between border-t border-white/[0.07] bg-white/[0.015] px-3.5 py-2">
            <span className="text-[11px] tabular-nums text-white/40">
              {lineCount} lines · {activeFile.content.length} chars
            </span>
            <button
              type="button"
              onClick={() => executeProgram()}
              disabled={runningCode}
              className="inline-flex h-7 items-center gap-1.5 rounded-lg bg-[#30d158] px-3 text-xs font-semibold text-black transition-all hover:opacity-90 active:scale-[0.97] disabled:opacity-50 cursor-pointer"
            >
              <Play className="size-3" />
              {runningCode ? 'Running…' : isRunnableProgram ? 'Run' : 'Preview'}
            </button>
          </div>
        </section>

        {/* Horizontal Resize Handle: Editor <-> Preview/Terminal */}
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize preview pane"
          onPointerDown={(e) => startDrag('right', e)}
          onPointerMove={handleDragMove}
          onPointerUp={endDrag}
          onPointerCancel={endDrag}
          onDoubleClick={() => setRightPaneWidth(380)}
          className="group relative hidden w-px flex-shrink-0 cursor-col-resize bg-white/[0.08] lg:block"
        >
          <div
            className={cn(
              'absolute inset-y-0 -left-[3px] -right-[3px] z-10 transition-colors',
              activeDrag === 'right'
                ? 'bg-[#30d158]/50'
                : 'group-hover:bg-white/20',
            )}
          />
        </div>

        {/* Right: Preview & Terminal */}
        <section
          ref={rightPaneRef}
          className="flex min-h-0 flex-shrink-0 flex-col bg-[#0b0d12] lg:w-[var(--ws-right)]"
        >
          <div
            className="flex min-h-[140px] flex-col"
            style={{ height: `${previewRatio * 100}%` }}
          >
            <div className="flex shrink-0 items-center justify-between border-b border-white/[0.07] bg-white/[0.015] px-3.5 py-2">
              <span className="text-xs font-semibold text-white/80">
                {isRunnableProgram ? `Output · ${activeFile.language}` : 'Preview'}
              </span>
              <button
                type="button"
                onClick={() => (isRunnableProgram ? executeProgram() : setPreviewNonce((value) => value + 1))}
                className="flex size-6 items-center justify-center rounded-md text-white/45 transition-colors hover:bg-white/[0.08] hover:text-white cursor-pointer"
                title={isRunnableProgram ? 'Run again' : 'Refresh preview'}
              >
                <RotateCcw className="size-3.5" />
              </button>
            </div>

            {isRunnableProgram ? (
              <div className="flex min-h-0 flex-1 flex-col justify-between p-3.5 font-mono text-xs">
                <div className="min-h-0 flex-1 overflow-y-auto whitespace-pre-wrap leading-relaxed">
                  {programOutput.status === 'idle' ? (
                    <span className="font-sans text-xs text-white/40">
                      Press Run to execute {activeFile.path}.
                    </span>
                  ) : (
                    <>
                      <div className="mb-2 flex items-center gap-2 font-sans text-[11px]">
                        <span className={programOutput.status === 'ok' ? 'font-medium text-[#30d158]' : 'font-medium text-[#ff453a]'}>
                          {programOutput.status === 'ok' ? 'Passed' : 'Failed'}
                        </span>
                        {programOutput.durationMs !== undefined && (
                          <span className="tabular-nums text-white/40">{programOutput.durationMs}ms</span>
                        )}
                      </div>
                      {programOutput.stdout && (
                        <div className="text-white/90">{programOutput.stdout}</div>
                      )}
                      {programOutput.stderr && (
                        <div className="mt-2 text-[#ff6961]">{programOutput.stderr}</div>
                      )}
                    </>
                  )}
                </div>
                <input
                  value={stdinText}
                  onChange={(e) => setStdinText(e.target.value)}
                  placeholder="Standard input…"
                  className="mt-2 w-full rounded-lg bg-white/[0.04] px-2.5 py-1.5 font-mono text-[11px] text-white/90 placeholder:text-white/30 outline-none ring-1 ring-white/[0.08] focus:ring-white/20"
                />
              </div>
            ) : (
              <iframe
                key={previewNonce}
                title="Code preview"
                srcDoc={previewDocument}
                sandbox="allow-scripts"
                className={cn(
                  'min-h-0 flex-1 bg-[#111318]',
                  activeDrag && 'pointer-events-none',
                )}
              />
            )}
          </div>

          {/* Vertical Resize Handle: Preview <-> Terminal */}
          <div
            role="separator"
            aria-orientation="horizontal"
            aria-label="Resize terminal height"
            onPointerDown={(e) => startDrag('vertical', e)}
            onPointerMove={handleDragMove}
            onPointerUp={endDrag}
            onPointerCancel={endDrag}
            onDoubleClick={() => setPreviewRatio(0.58)}
            className="group relative h-px w-full flex-shrink-0 cursor-row-resize bg-white/[0.08]"
          >
            <div
              className={cn(
                'absolute inset-x-0 -top-[3px] -bottom-[3px] z-10 transition-colors',
                activeDrag === 'vertical'
                  ? 'bg-[#30d158]/50'
                  : 'group-hover:bg-white/20',
              )}
            />
          </div>

          {/* Terminal */}
          <div className="flex min-h-[120px] flex-1 flex-col">
            <div className="flex shrink-0 items-center justify-between border-b border-white/[0.07] bg-white/[0.015] px-3.5 py-2">
              <span className="flex items-center gap-1.5 text-xs font-semibold text-white/80">
                <TerminalSquare className="size-3.5 text-white/50" />
                Terminal
              </span>
              {terminalLines.length > 0 && (
                <button
                  type="button"
                  onClick={() => setTerminalLines([])}
                  className="text-[11px] text-white/40 hover:text-white/80 transition-colors cursor-pointer"
                >
                  Clear
                </button>
              )}
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto whitespace-pre-wrap p-3 font-mono text-[11px] leading-relaxed text-white/65">
              {(!liveWorkspace?.terminal?.length && terminalLines.length === 0) ? (
                <span className="font-sans text-xs text-white/35">
                  {isLiveRun ? 'Waiting for commands…' : 'Ready'}
                </span>
              ) : (
                <>
                  {liveWorkspace?.terminal?.map((entry) => (
                    <div
                      key={entry.id}
                      className={cn(
                        'break-words',
                        entry.type === 'cmd' && 'mt-1.5 font-medium text-white/95',
                        entry.type === 'stderr' && 'text-[#ff6961]',
                        entry.type === 'check' && (entry.text.startsWith('Passed') ? 'text-[#30d158]' : 'text-[#ff6961]'),
                        entry.type === 'info' && 'text-white/45',
                      )}
                    >
                      {entry.type === 'info' && (
                        <span className="mr-1.5 text-[10px] text-white/30 tabular-nums">{entry.timestamp}</span>
                      )}
                      {entry.text}
                    </div>
                  ))}
                  {terminalLines.map((line, index) => (
                    <div
                      key={`${line}-${index}`}
                      className={
                        line.startsWith('$')
                          ? 'mt-1.5 text-[#30d158]'
                          : line.startsWith('[stderr]') || line.startsWith('[error]')
                          ? 'text-[#ff6961]'
                          : ''
                      }
                    >
                      {line}
                    </div>
                  ))}
                  <div ref={terminalEndRef} />
                </>
              )}
            </div>

            <form
              onSubmit={(event) => {
                event.preventDefault();
                runCommand();
              }}
              className="flex items-center gap-2 border-t border-white/[0.07] bg-white/[0.015] px-3 py-2"
            >
              <span className="font-mono text-xs text-[#30d158]">$</span>
              <input
                value={terminalInput}
                onChange={(event) => setTerminalInput(event.target.value)}
                placeholder="run, test, ls, clear…"
                className="min-w-0 flex-1 bg-transparent font-mono text-[11.5px] text-white placeholder:text-white/30 outline-none"
                aria-label="Terminal command"
              />
              <button
                type="submit"
                className="flex size-6 items-center justify-center rounded-md text-white/45 transition-colors hover:bg-white/[0.08] hover:text-white cursor-pointer"
                aria-label="Run command"
              >
                <Send className="size-3.5" />
              </button>
            </form>
          </div>
        </section>
      </div>

      {/* ── Bottom Reply / Task Bar ── */}
      {onReply ? (
        <SwarmReplyBar
          onSend={onReply}
          busy={replyBusy}
          disabled={false}
          onStop={onStopRun}
          stopping={stopBusy}
          placeholder={
            isLiveRun
              ? 'Send follow-up instructions (updates this workspace run in place)…'
              : 'Suggest UI, layout, or code changes (attach images or files)…'
          }
        />
      ) : (
        <div className="flex shrink-0 items-center gap-2.5 border-t border-white/[0.08] bg-white/[0.02] px-3.5 py-2.5 backdrop-blur-xl">
          <input
            value={objective}
            onChange={(event) => onObjectiveChange(event.target.value)}
            placeholder="Describe a task to build in Workspace…"
            className="h-8 min-w-0 flex-1 rounded-xl bg-white/[0.04] px-3 text-xs text-white placeholder:text-white/35 outline-none ring-1 ring-white/[0.08] transition-colors focus:bg-white/[0.06] focus:ring-white/20"
          />
          <button
            type="button"
            onClick={onRunMission}
            className="inline-flex h-8 shrink-0 items-center justify-center gap-1.5 rounded-xl bg-[#30d158] px-3.5 text-xs font-semibold text-black transition-all hover:opacity-90 active:scale-[0.97] cursor-pointer"
          >
            <Play className="size-3" />
            Run
          </button>
        </div>
      )}
    </div>
  );
}
