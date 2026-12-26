/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import React, { useState, useMemo, useRef, useCallback, useEffect } from 'react';
import {
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Search,
  KeyRound,
  X,
} from 'lucide-react';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import {
  getModelIcon,
  type AIPromptModel,
  NVIDIA_ICON,
  GROQ_ICON,
  OPENAI_ICON,
  ANTHROPIC_ICON,
  GEMINI_ICON,
  DEEPSEEK_ICON,
  OPENROUTER_ICON,
  OLLAMA_ICON,
} from '@/components/kokonutui/ai-prompt';
import {
  BYOK_PROVIDERS,
  OLLAMA_LOCAL_PROVIDER,
  type AiProviderId,
  getProviderForModel,
} from '@/lib/byok-storage';
import { cn } from '@/lib/utils';

export interface SwarmModelSelectProps {
  value: string;
  onChange: (modelId: string, provider?: string) => void;
  models: AIPromptModel[];
  onOpenByok?: () => void;
  className?: string;
  align?: 'start' | 'center' | 'end';
  side?: 'top' | 'bottom';
  disabled?: boolean;
}

const PROVIDER_TABS: {
  id: 'all' | AiProviderId;
  shortLabel: string;
  icon?: React.ReactNode;
}[] = [
  { id: 'all', shortLabel: 'All' },
  { id: 'ollama', shortLabel: 'Ollama', icon: OLLAMA_ICON },
  { id: 'nvidia', shortLabel: 'NVIDIA', icon: NVIDIA_ICON },
  { id: 'groq', shortLabel: 'Groq', icon: GROQ_ICON },
  { id: 'openai', shortLabel: 'OpenAI', icon: OPENAI_ICON },
  { id: 'anthropic', shortLabel: 'Claude', icon: ANTHROPIC_ICON },
  { id: 'google', shortLabel: 'Google', icon: GEMINI_ICON },
  { id: 'deepseek', shortLabel: 'DeepSeek', icon: DEEPSEEK_ICON },
  { id: 'openrouter', shortLabel: 'OpenRouter', icon: OPENROUTER_ICON },
];

export function SwarmModelSelect({
  value,
  onChange,
  models,
  onOpenByok,
  className,
  align = 'start',
  side = 'bottom',
  disabled = false,
}: SwarmModelSelectProps) {
  const [activeTab, setActiveTab] = useState<'all' | AiProviderId>('all');
  const [searchQuery, setSearchQuery] = useState('');
  const searchInputRef = useRef<HTMLInputElement>(null);
  const tabsContainerRef = useRef<HTMLDivElement>(null);
  const [canScrollLeft, setCanScrollLeft] = useState(false);
  const [canScrollRight, setCanScrollRight] = useState(false);

  const updateScrollState = useCallback(() => {
    const el = tabsContainerRef.current;
    if (!el) return;
    setCanScrollLeft(el.scrollLeft > 2);
    setCanScrollRight(el.scrollLeft + el.clientWidth < el.scrollWidth - 2);
  }, []);

  useEffect(() => {
    updateScrollState();
    const el = tabsContainerRef.current;
    if (!el) return;
    const ro = new ResizeObserver(updateScrollState);
    ro.observe(el);
    return () => ro.disconnect();
  }, [updateScrollState]);

  const scrollTabs = (offset: number) => {
    tabsContainerRef.current?.scrollBy({ left: offset, behavior: 'smooth' });
  };

  const activeModelObj = useMemo(() => {
    const found = models.find((m) => m.id === value);
    if (found) return found;
    return (
      models[0] || {
        id: value || 'nvidia/nemotron-3.5-lightning-30b-a3b',
        name: 'Nemotron 3.5 30B',
        provider: 'nvidia',
        badge: 'Thinking',
      }
    );
  }, [models, value]);

  const activeProviderConfig = useMemo(() => {
    const provId = activeModelObj.provider || getProviderForModel(activeModelObj.id);
    if (provId === 'ollama') return OLLAMA_LOCAL_PROVIDER;
    return BYOK_PROVIDERS.find((p) => p.id === provId) || BYOK_PROVIDERS[0];
  }, [activeModelObj]);

  const filteredModels = useMemo(() => {
    const q = searchQuery.toLowerCase().trim();
    return models.filter((m) => {
      const modelProvider = m.provider || getProviderForModel(m.id);
      const matchesTab = activeTab === 'all' || modelProvider === activeTab;
      if (!matchesTab) return false;

      if (!q) return true;
      return (
        m.name.toLowerCase().includes(q) ||
        m.id.toLowerCase().includes(q) ||
        (m.badge && m.badge.toLowerCase().includes(q)) ||
        modelProvider.toLowerCase().includes(q)
      );
    });
  }, [models, activeTab, searchQuery]);

  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        type="button"
        disabled={disabled}
        className={cn(
          'group relative flex w-full items-center justify-between gap-2 rounded-xl border border-white/[0.08] bg-white/[0.035] px-2.5 py-2 text-left text-xs text-white transition-all cursor-pointer outline-none select-none active:scale-[0.985]',
          'hover:border-white/[0.16] hover:bg-white/[0.06] focus-visible:border-[#30d158]/60',
          disabled && 'opacity-50 pointer-events-none cursor-not-allowed',
          className
        )}
      >
        <div className="flex min-w-0 flex-1 items-center gap-2">
          <div className="flex size-6 flex-shrink-0 items-center justify-center rounded-lg border border-white/[0.08] bg-white/[0.04]">
            {activeModelObj.icon || getModelIcon(activeModelObj.id, activeModelObj.provider)}
          </div>
          <div className="flex min-w-0 flex-1 flex-col">
            <div className="flex items-center gap-1.5 leading-tight">
              <span className="truncate font-medium text-white/95">
                {activeModelObj.name}
              </span>
              {(activeModelObj.isLocal || activeModelObj.provider === 'ollama') ? (
                <span
                  title="Local Ollama model — no API key required"
                  className="inline-flex flex-shrink-0 items-center gap-0.5 rounded-full bg-emerald-400/15 px-1.5 py-[1px] text-[9px] font-medium text-emerald-300 leading-none"
                >
                  Local
                </span>
              ) : activeModelObj.hasCustomKey && (
                <span
                  title="Custom API key configured"
                  className="inline-flex flex-shrink-0 items-center gap-0.5 rounded-full bg-[#30d158]/15 px-1.5 py-[1px] text-[9px] font-medium text-[#30d158] leading-none"
                >
                  Key
                </span>
              )}
            </div>
            <div className="mt-0.5 flex items-center gap-1 text-[10.5px] leading-none text-white/45">
              <span className="truncate">{activeProviderConfig.name}</span>
              {activeModelObj.badge && (
                <>
                  <span className="text-white/25">·</span>
                  <span className="truncate">{activeModelObj.badge}</span>
                </>
              )}
            </div>
          </div>
        </div>
        <ChevronDown className="size-3.5 flex-shrink-0 text-white/40 transition-colors group-hover:text-white/70" />
      </DropdownMenuTrigger>

      <DropdownMenuContent
        align={align}
        side={side}
        sideOffset={6}
        className="z-[9999] flex w-[330px] sm:w-[356px] max-w-[calc(100vw-32px)] flex-col overflow-hidden rounded-2xl border border-white/[0.12] bg-[#161920]/95 p-0 text-xs text-white shadow-2xl backdrop-blur-2xl"
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-white/[0.08] px-3 py-2.5">
          <span className="text-xs font-semibold text-white/90">Models</span>
          {onOpenByok && (
            <button
              type="button"
              onClick={(e) => {
                e.preventDefault();
                e.stopPropagation();
                onOpenByok();
              }}
              className="inline-flex items-center gap-1 rounded-lg bg-white/[0.06] px-2 py-1 text-[11px] font-medium text-white/80 transition-colors hover:bg-white/[0.12] hover:text-white cursor-pointer"
            >
              <KeyRound className="size-3 text-[#30d158]" />
              API Keys
            </button>
          )}
        </div>

        {/* Provider Filter Tabs */}
        <div className="relative border-b border-white/[0.07]">
          {canScrollLeft && (
            <div className="pointer-events-none absolute left-0 top-0 bottom-0 z-10 flex items-center bg-gradient-to-r from-[#161920] via-[#161920]/90 to-transparent pl-1 pr-3">
              <button
                type="button"
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  scrollTabs(-110);
                }}
                className="pointer-events-auto flex size-5 items-center justify-center rounded-full border border-white/10 bg-[#1c2028] text-white/70 hover:text-white transition-colors cursor-pointer"
                aria-label="Scroll left"
              >
                <ChevronLeft className="size-3" />
              </button>
            </div>
          )}

          {canScrollRight && (
            <div className="pointer-events-none absolute right-0 top-0 bottom-0 z-10 flex items-center justify-end bg-gradient-to-l from-[#161920] via-[#161920]/90 to-transparent pr-1 pl-3">
              <button
                type="button"
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  scrollTabs(110);
                }}
                className="pointer-events-auto flex size-5 items-center justify-center rounded-full border border-white/10 bg-[#1c2028] text-white/70 hover:text-white transition-colors cursor-pointer"
                aria-label="Scroll right"
              >
                <ChevronRight className="size-3" />
              </button>
            </div>
          )}

          <div
            ref={tabsContainerRef}
            onScroll={updateScrollState}
            onWheel={(e) => {
              if (e.deltaY !== 0) {
                e.currentTarget.scrollLeft += e.deltaY;
              }
            }}
            className="flex items-center gap-1 overflow-x-auto px-2.5 py-2 custom-horizontal-scrollbar select-none"
          >
            {PROVIDER_TABS.map((tab) => {
              const isActive = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    setActiveTab(tab.id);
                    (e.currentTarget as HTMLElement).scrollIntoView({
                      behavior: 'smooth',
                      inline: 'nearest',
                      block: 'nearest',
                    });
                  }}
                  className={cn(
                    'inline-flex flex-shrink-0 items-center gap-1.5 rounded-lg px-2.5 py-1 text-[11px] font-medium whitespace-nowrap transition-colors cursor-pointer',
                    isActive
                      ? 'bg-white/[0.14] text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.08)]'
                      : 'text-white/50 hover:bg-white/[0.06] hover:text-white/85'
                  )}
                >
                  {tab.icon && <span className="flex-shrink-0">{tab.icon}</span>}
                  <span>{tab.shortLabel}</span>
                </button>
              );
            })}
          </div>
        </div>

        {/* Search Input */}
        <div className="border-b border-white/[0.07] p-2">
          <div className="relative flex items-center">
            <Search className="pointer-events-none absolute left-2.5 size-3.5 text-white/35" />
            <input
              ref={searchInputRef}
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              onClick={(e) => e.stopPropagation()}
              onKeyDown={(e) => e.stopPropagation()}
              placeholder="Search models…"
              className="h-8 w-full rounded-lg bg-white/[0.05] pl-8 pr-7 text-xs text-white placeholder-white/35 outline-none ring-1 ring-white/[0.07] transition-colors focus:bg-white/[0.08] focus:ring-white/20"
            />
            {searchQuery && (
              <button
                type="button"
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  setSearchQuery('');
                  searchInputRef.current?.focus();
                }}
                className="absolute right-2 text-white/40 hover:text-white cursor-pointer"
                aria-label="Clear search"
              >
                <X className="size-3.5" />
              </button>
            )}
          </div>
        </div>

        {/* Models List */}
        <div className="max-h-[248px] space-y-0.5 overflow-y-auto p-1.5 custom-scrollbar">
          {filteredModels.length === 0 ? (
            <div className="py-8 text-center text-xs text-white/40">
              No models found
            </div>
          ) : (
            filteredModels.map((m) => {
              const isSelected = m.id === value;
              const provId = m.provider || getProviderForModel(m.id);
              const provConfig =
                provId === 'ollama'
                  ? OLLAMA_LOCAL_PROVIDER
                  : BYOK_PROVIDERS.find((p) => p.id === provId);

              return (
                <DropdownMenuItem
                  key={`${provId}:${m.id}`}
                  onClick={() => onChange(m.id, provId)}
                  onSelect={() => onChange(m.id, provId)}
                  className={cn(
                    'flex w-full items-center justify-between gap-2 rounded-xl px-2.5 py-2 text-left transition-colors cursor-pointer outline-none',
                    isSelected
                      ? 'bg-white/[0.1] text-white'
                      : 'text-white/80 hover:bg-white/[0.05] hover:text-white'
                  )}
                >
                  <div className="flex min-w-0 flex-1 items-center gap-2.5">
                    <div className="flex size-6 flex-shrink-0 items-center justify-center rounded-lg border border-white/[0.08] bg-white/[0.04]">
                      {m.icon || getModelIcon(m.id, provId)}
                    </div>
                    <div className="flex min-w-0 flex-1 flex-col">
                      <div className="flex items-center gap-1.5 leading-tight">
                        <span className={cn('truncate text-xs', isSelected ? 'font-semibold text-white' : 'font-medium text-white/90')}>
                          {m.name}
                        </span>
                        {(m.isLocal || provId === 'ollama') ? (
                          <span className="inline-flex flex-shrink-0 items-center rounded-full bg-emerald-400/15 px-1.5 py-[1px] text-[9px] font-medium text-emerald-300">
                            Local · No Key
                          </span>
                        ) : m.hasCustomKey && (
                          <span className="inline-flex flex-shrink-0 items-center rounded-full bg-[#30d158]/15 px-1.5 py-[1px] text-[9px] font-medium text-[#30d158]">
                            Key
                          </span>
                        )}
                      </div>
                      <div className="mt-0.5 flex items-center gap-1.5 text-[10.5px] leading-none text-white/45">
                        <span>{provConfig?.name || provId}</span>
                        {m.badge && (
                          <>
                            <span className="text-white/25">·</span>
                            <span className="truncate">{m.badge}</span>
                          </>
                        )}
                      </div>
                    </div>
                  </div>

                  {isSelected && (
                    <Check className="size-3.5 flex-shrink-0 text-[#30d158]" />
                  )}
                </DropdownMenuItem>
              );
            })
          )}
        </div>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
