'use client';

import { useState } from 'react';
import { isTauri } from '@tauri-apps/api/core';
import { open } from '@tauri-apps/plugin-dialog';
import { prismFetch } from '@/lib/desktop-api';

interface ImportResult {
  database: string;
  rowsImported: number;
  backup: string | null;
}

interface ImportSummary {
  databases: ImportResult[];
  secretsImported: number;
}

export function DesktopDataMigration() {
  const [sourceDirectory, setSourceDirectory] = useState('');
  const [legacyFernetKey, setLegacyFernetKey] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [results, setResults] = useState<ImportSummary | null>(null);

  if (!isTauri()) return null;

  const chooseDirectory = async () => {
    const path = await open({
      directory: true,
      multiple: false,
      title: 'Choose the old PrismSpace backend or project folder',
    });
    if (typeof path === 'string') {
      setSourceDirectory(path);
      setError('');
      setResults(null);
    }
  };

  const importData = async () => {
    if (!sourceDirectory || busy) return;
    setBusy(true);
    setError('');
    setResults(null);
    try {
      const response = await prismFetch('/api/desktop/migrate-data', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ sourceDirectory, legacyFernetKey: legacyFernetKey || null }),
        cache: 'no-store',
      });
      const payload = await response.json();
      if (!response.ok) throw new Error(payload?.error ?? 'PrismSpace data import failed.');
      setResults({
        databases: payload.databases as ImportResult[],
        secretsImported: Number(payload.secretsImported) || 0,
      });
      setLegacyFernetKey('');
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'PrismSpace data import failed.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="rounded-xl border border-white/10 bg-black/20 p-3.5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold text-white/95">Import existing PrismSpace data</h3>
          <p className="mt-1 max-w-3xl text-xs leading-relaxed text-slate-400">
            Close the old PrismSpace backend first. Choose its backend folder or the project folder. Existing desktop rows are kept; imported rows are added without replacing them, and the old files stay untouched.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void chooseDirectory()}
          className="rounded-lg border border-white/15 bg-white/5 px-3 py-2 text-xs text-white hover:bg-white/10"
        >
          {sourceDirectory ? 'Choose another folder' : 'Choose old data folder'}
        </button>
      </div>

      {sourceDirectory && <p className="mt-2 break-all text-[11px] text-slate-500">{sourceDirectory}</p>}

      <div className="mt-3 flex flex-wrap items-end gap-2">
        <label className="min-w-[260px] flex-1 text-[11px] text-slate-400">
          Old FERNET_KEY (only needed when importing saved Google/GitHub OAuth tokens)
          <input
            type="password"
            value={legacyFernetKey}
            onChange={(event) => setLegacyFernetKey(event.target.value)}
            autoComplete="off"
            spellCheck={false}
            className="mt-1 w-full rounded-lg border border-white/10 bg-black/40 px-3 py-2 text-xs text-white outline-none focus:border-emerald-400/50"
          />
        </label>
        <button
          type="button"
          onClick={() => void importData()}
          disabled={!sourceDirectory || busy}
          className="rounded-lg bg-emerald-500/15 px-3 py-2 text-xs font-medium text-emerald-300 disabled:cursor-not-allowed disabled:opacity-40"
        >
          {busy ? 'Importing…' : 'Import data'}
        </button>
      </div>

      {error && <p role="alert" className="mt-2 text-xs text-rose-300">{error}</p>}
      {results && (
        <div role="status" className="mt-2 text-xs text-emerald-300">
          Imported {results.databases.length} database{results.databases.length === 1 ? '' : 's'}: {results.databases.map((item) => `${item.database} (${item.rowsImported} rows)`).join(', ')}. Encrypted and imported {results.secretsImported} saved setting{results.secretsImported === 1 ? '' : 's'}.
        </div>
      )}
      <p className="mt-2 text-[11px] leading-relaxed text-slate-500">
        The previous encryption key is sent only to the local backend for token re-encryption and is cleared from this form after a successful import. Saved MCP tokens are encrypted into desktop user data with the key kept in Windows Credential Manager or Linux Secret Service.
      </p>
    </section>
  );
}
