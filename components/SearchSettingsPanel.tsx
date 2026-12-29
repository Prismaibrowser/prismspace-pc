/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import { useEffect, useState } from 'react';
import { CheckCircle2, Globe, Loader2 } from 'lucide-react';
import toast from 'react-hot-toast';
import { AppleSwitch } from '@/components/unlumen-ui/apple-switch';
import { prismFetch } from '@/lib/desktop-api';
import {
  updateAppSettings,
  type AppSettings,
  type SearchEngineId,
  type SearchSettings,
} from '@/lib/desktop-settings';

const PRIMARY_ENGINES: { id: SearchEngineId; label: string; note: string }[] = [
  { id: 'google', label: 'Google', note: 'Primary web search (default)' },
  { id: 'brave', label: 'Brave', note: 'Independent web index' },
  { id: 'duckduckgo', label: 'DuckDuckGo', note: 'Privacy-focused search' },
  { id: 'bing', label: 'Bing', note: 'Microsoft fallback coverage' },
  { id: 'yahoo', label: 'Yahoo', note: 'Additional discovery' },
  { id: 'yandex', label: 'Yandex', note: 'International search' },
  { id: 'baidu', label: 'Baidu', note: 'Chinese-language research' },
  { id: 'startpage', label: 'Startpage', note: 'Private Google results' },
  { id: 'google_scholar', label: 'Google Scholar', note: 'Academic papers' },
  { id: 'google_news', label: 'Google News', note: 'Current events' },
];

const ALT_ENGINE_OPTIONS: { id: SearchEngineId; label: string }[] = [
  { id: 'brave', label: 'Brave' },
  { id: 'duckduckgo', label: 'DuckDuckGo' },
  { id: 'bing', label: 'Bing' },
  { id: 'yahoo', label: 'Yahoo' },
  { id: 'yandex', label: 'Yandex' },
  { id: 'baidu', label: 'Baidu' },
  { id: 'startpage', label: 'Startpage' },
];

export function SearchSettingsPanel({
  settings,
  onSettingsUpdated,
}: {
  settings: AppSettings;
  onSettingsUpdated: (next: AppSettings) => void;
}) {
  const [saving, setSaving] = useState(false);
  const [serpApiConfigured, setSerpApiConfigured] = useState<boolean | null>(null);

  useEffect(() => {
    prismFetch('/api/agent-swarm/search/providers', { cache: 'no-store' })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (data?.optional_apis?.[0]) {
          setSerpApiConfigured(Boolean(data.optional_apis[0].configured));
        }
      })
      .catch(() => setSerpApiConfigured(null));
  }, []);

  const searchCfg = settings.search;

  const applyPatch = async (patch: Partial<SearchSettings>) => {
    setSaving(true);
    const nextSearch: SearchSettings = { ...searchCfg, ...patch };
    try {
      const updated = await updateAppSettings({ search: nextSearch });
      onSettingsUpdated(updated);
      void prismFetch('/api/agent-swarm/search/config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(updated.search),
      }).catch(() => undefined);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : 'Failed to save search settings');
    } finally {
      setSaving(false);
    }
  };

  const toggleAltEngine = (engId: SearchEngineId) => {
    if (engId === searchCfg.default_engine) return;
    const exists = searchCfg.alternative_engines.includes(engId);
    const nextAlts = exists
      ? searchCfg.alternative_engines.filter((e) => e !== engId)
      : [...searchCfg.alternative_engines, engId];
    void applyPatch({ alternative_engines: nextAlts });
  };

  return (
    <div className="space-y-5">
      <section className="divide-y divide-white/[0.06] rounded-xl border border-white/[0.07] bg-white/[0.015]">
        <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3.5">
          <div>
            <div className="text-[13px] font-medium text-slate-100">Default search engine</div>
            <div className="mt-0.5 text-xs text-slate-400">
              Used by Obscura Browser, address bar, and agent research
            </div>
          </div>
          <div className="flex items-center gap-2">
            {saving && <Loader2 className="size-3.5 animate-spin text-[#00df81]" />}
            <select
              aria-label="Default search engine"
              value={searchCfg.default_engine}
              onChange={(e) => void applyPatch({ default_engine: e.target.value as SearchEngineId })}
              className="h-8 rounded-lg border border-white/[0.1] bg-[#0d1118] px-2.5 text-xs text-slate-100 focus:border-[#00df81]/50 focus:outline-none"
            >
              {PRIMARY_ENGINES.map((eng) => (
                <option key={eng.id} value={eng.id}>
                  {eng.label} — {eng.note}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="space-y-2.5 px-4 py-3.5">
          <div>
            <div className="text-[13px] font-medium text-slate-100">Alternative search engines</div>
            <div className="mt-0.5 text-xs text-slate-400">
              Used for automatic fallback and concurrent multi-engine discovery
            </div>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {ALT_ENGINE_OPTIONS.map((eng) => {
              const isDefault = eng.id === searchCfg.default_engine;
              const selected = !isDefault && searchCfg.alternative_engines.includes(eng.id);
              return (
                <button
                  key={eng.id}
                  type="button"
                  disabled={isDefault}
                  onClick={() => toggleAltEngine(eng.id)}
                  className={`rounded-md border px-2.5 py-1 text-xs transition-colors cursor-pointer disabled:opacity-40 ${
                    selected
                      ? 'border-[#00df81]/40 bg-[#00df81]/12 text-[#00df81]'
                      : 'border-white/[0.08] bg-white/[0.03] text-slate-300 hover:bg-white/[0.08]'
                  }`}
                >
                  {eng.label}
                </button>
              );
            })}
          </div>
        </div>

        <div className="flex items-center justify-between gap-4 px-4 py-3.5">
          <div>
            <div className="text-[13px] font-medium text-slate-100">Automatic fallback</div>
            <div className="mt-0.5 text-xs text-slate-400">
              Switch to alternative engines if the primary provider is blocked or returns empty results
            </div>
          </div>
          <AppleSwitch
            checked={searchCfg.auto_fallback}
            onCheckedChange={(checked) => void applyPatch({ auto_fallback: checked })}
            size="sm"
            aria-label="Automatic search fallback"
          />
        </div>

        <div className="flex items-center justify-between gap-4 px-4 py-3.5">
          <div>
            <div className="text-[13px] font-medium text-slate-100">Multi-engine search</div>
            <div className="mt-0.5 text-xs text-slate-400">
              Allow bounded concurrent queries across alternative engines for complex research
            </div>
          </div>
          <AppleSwitch
            checked={searchCfg.multi_engine_enabled}
            onCheckedChange={(checked) => void applyPatch({ multi_engine_enabled: checked })}
            size="sm"
            aria-label="Multi-engine search"
          />
        </div>

        <div className="grid grid-cols-1 gap-3 px-4 py-3.5 sm:grid-cols-2">
          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1">Language</label>
            <select
              aria-label="Search language"
              value={searchCfg.language}
              onChange={(e) => void applyPatch({ language: e.target.value })}
              className="h-8 w-full rounded-lg border border-white/[0.1] bg-[#0d1118] px-2.5 text-xs text-slate-100 focus:outline-none"
            >
              <option value="en">English (en)</option>
              <option value="es">Spanish (es)</option>
              <option value="fr">French (fr)</option>
              <option value="de">German (de)</option>
              <option value="ja">Japanese (ja)</option>
              <option value="zh">Chinese (zh)</option>
              <option value="hi">Hindi (hi)</option>
            </select>
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1">Region</label>
            <select
              aria-label="Search region"
              value={searchCfg.region}
              onChange={(e) => void applyPatch({ region: e.target.value })}
              className="h-8 w-full rounded-lg border border-white/[0.1] bg-[#0d1118] px-2.5 text-xs text-slate-100 focus:outline-none"
            >
              <option value="us">United States (google.com)</option>
              <option value="in">India (google.co.in)</option>
              <option value="uk">United Kingdom (google.co.uk)</option>
              <option value="ca">Canada (google.ca)</option>
              <option value="au">Australia (google.com.au)</option>
              <option value="de">Germany (google.de)</option>
              <option value="fr">France (google.fr)</option>
              <option value="jp">Japan (google.co.jp)</option>
              <option value="sg">Singapore (google.com.sg)</option>
            </select>
          </div>

          <div>
            <label className="block text-xs font-medium text-slate-300 mb-1">Safe search</label>
            <select
              aria-label="Safe search"
              value={searchCfg.safe_search}
              onChange={(e) =>
                void applyPatch({ safe_search: e.target.value as SearchSettings['safe_search'] })
              }
              className="h-8 w-full rounded-lg border border-white/[0.1] bg-[#0d1118] px-2.5 text-xs text-slate-100 focus:outline-none"
            >
              <option value="moderate">Moderate</option>
              <option value="strict">Strict</option>
              <option value="off">Off</option>
            </select>
          </div>

          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1">Max concurrent</label>
              <select
                aria-label="Max concurrent searches"
                value={searchCfg.max_concurrent_searches}
                onChange={(e) => void applyPatch({ max_concurrent_searches: Number(e.target.value) })}
                className="h-8 w-full rounded-lg border border-white/[0.1] bg-[#0d1118] px-2 text-xs text-slate-100 focus:outline-none"
              >
                {[1, 2, 3, 4, 5, 6].map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-300 mb-1">Result limit</label>
              <select
                aria-label="Default result limit"
                value={searchCfg.result_limit}
                onChange={(e) => void applyPatch({ result_limit: Number(e.target.value) })}
                className="h-8 w-full rounded-lg border border-white/[0.1] bg-[#0d1118] px-2 text-xs text-slate-100 focus:outline-none"
              >
                {[5, 10, 15, 20, 30].map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
            </div>
          </div>
        </div>
      </section>

      <div className="flex items-center justify-between rounded-xl border border-white/[0.07] bg-white/[0.015] px-4 py-3 text-xs">
        <div className="flex items-center gap-2 text-slate-300">
          <Globe className="size-3.5 text-[#00df81]" />
          <span>Optional SerpApi Adapter (`SERPAPI_API_KEY` env / backend secrets)</span>
        </div>
        <span className="inline-flex items-center gap-1 text-slate-400">
          {serpApiConfigured ? (
            <>
              <CheckCircle2 className="size-3.5 text-[#00df81]" />
              Configured on backend
            </>
          ) : (
            'Using Obscura Browser (no key required)'
          )}
        </span>
      </div>
    </div>
  );
}
