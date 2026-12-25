/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
'use client';

import type { PlanStepStatus, SwarmAgent, SwarmPlanStep } from '@/lib/agent-swarm-client';
import { cn } from '@/lib/utils';

interface SwarmExecutionPlanProps {
  agent?: SwarmAgent;
  steps?: SwarmPlanStep[];
  compact?: boolean;
  className?: string;
}

function StepFourDotGlyph() {
  return (
    <span
      className="relative grid size-3.5 shrink-0 grid-cols-2 place-items-center gap-[2px] p-[1.5px]"
      aria-hidden="true"
    >
      <span className="size-[3.5px] rounded-full bg-white/85 animate-pulse motion-reduce:animate-none" />
      <span
        className="size-[3.5px] rounded-full bg-white/55 animate-pulse motion-reduce:animate-none"
        style={{ animationDelay: '180ms' }}
      />
      <span
        className="size-[3.5px] rounded-full bg-white/55 animate-pulse motion-reduce:animate-none"
        style={{ animationDelay: '360ms' }}
      />
      <span
        className="size-[3.5px] rounded-full bg-white/85 animate-pulse motion-reduce:animate-none"
        style={{ animationDelay: '540ms' }}
      />
    </span>
  );
}

function StepStatusIcon({ status }: { status: PlanStepStatus }) {
  if (status === 'done') {
    return (
      <svg
        viewBox="0 0 16 16"
        className="size-3.5 shrink-0 text-white/40"
        fill="none"
        aria-hidden="true"
      >
        <circle cx="8" cy="8" r="6.25" stroke="currentColor" strokeWidth="1.25" />
        <path
          d="M5.4 8.2L7.1 9.9L10.7 6.3"
          stroke="currentColor"
          strokeWidth="1.35"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    );
  }

  if (status === 'in_progress') {
    return <StepFourDotGlyph />;
  }

  if (status === 'failed') {
    return (
      <svg
        viewBox="0 0 16 16"
        className="size-3.5 shrink-0 text-[#ff6961]"
        fill="none"
        aria-hidden="true"
      >
        <circle cx="8" cy="8" r="6.25" stroke="currentColor" strokeWidth="1.25" />
        <path
          d="M6 6l4 4M10 6l-4 4"
          stroke="currentColor"
          strokeWidth="1.35"
          strokeLinecap="round"
        />
      </svg>
    );
  }

  if (status === 'cancelled' || status === 'skipped') {
    return (
      <span
        className="size-3.5 shrink-0 rounded-full border border-dashed border-white/25"
        aria-hidden="true"
      />
    );
  }

  return (
    <span
      className="size-3.5 shrink-0 rounded-full border border-white/35"
      aria-hidden="true"
    />
  );
}

function cleanAssignmentTitle(raw: unknown, fallback: string): string {
  const text = typeof raw === 'string' ? raw.trim() : '';
  if (!text) return fallback;
  const cleaned = text
    .replace(/^(primary objective:|your assigned subtask[^:]*:|independently search[^:]*for|separately search[^:]*for|conduct an independent search[^:]*for)\s*/i, '')
    .replace(/\s+/g, ' ')
    .trim();
  if (!cleaned) return fallback;
  if (cleaned.length <= 54) return cleaned[0].toUpperCase() + cleaned.slice(1);
  return `${cleaned[0].toUpperCase()}${cleaned.slice(1, 51).trimEnd()}…`;
}

export function resolveAgentPlanSteps(agent?: SwarmAgent): SwarmPlanStep[] {
  if (!agent) return [];
  if (agent.execution_plan && agent.execution_plan.length > 0) {
    return agent.execution_plan;
  }

  const maxAgents = Math.min(4, Math.max(1, agent.max_agents || 1));
  const assignments = agent.semantic_plan?.assignments ?? [];
  const isDone = agent.status === 'completed';
  const isCancelled = agent.status === 'cancelled';
  const isFailed = agent.status === 'failed';
  const isPlanning = agent.status === 'initialising' || agent.status === 'planning';
  const node = agent.graph_node || '';

  const planStatus: PlanStepStatus = isDone || (!isPlanning && !isCancelled && !isFailed)
    ? 'done'
    : isPlanning
    ? 'in_progress'
    : isFailed
    ? 'failed'
    : 'cancelled';

  const steps: SwarmPlanStep[] = [
    {
      id: 'fallback-plan',
      title: 'Inspect task scope and assign workers',
      status: planStatus,
      phase: 'plan',
    },
  ];

  const workerCountExec = maxAgents === 1 ? 1 : maxAgents >= 3 ? 3 : 2;
  const inVerify = node === 'agent_d_verify' || node === 'validate_node' || node === 'combine_ab';

  for (let i = 0; i < workerCountExec; i += 1) {
    const workerId = `Agent-${String.fromCharCode(65 + i)}`;
    const assignment = assignments.find((a) => a.worker === workerId);
    const title = cleanAssignmentTitle(
      assignment?.subtask,
      i === 0
        ? cleanAssignmentTitle(agent.objective, 'Execute primary objective')
        : i === 1
        ? 'Analyze details and gather supporting data'
        : 'Gather MCP context and parallel checks',
    );

    let status: PlanStepStatus = 'pending';
    if (isDone || inVerify) status = 'done';
    else if (isCancelled) status = isPlanning ? 'pending' : 'cancelled';
    else if (isFailed) status = isPlanning ? 'pending' : 'failed';
    else if (agent.status === 'running' || agent.status === 'awaiting_approval') {
      if (agent.semantic_plan?.tab_mode === 'same_tab') {
        if (node === 'shared_agent_a') status = i === 0 ? 'in_progress' : 'pending';
        else if (node === 'shared_agent_b') status = i === 0 ? 'done' : i === 1 ? 'in_progress' : 'pending';
        else if (node === 'agent_c_mcp') status = i < 2 ? 'done' : 'in_progress';
        else status = i === 0 ? 'in_progress' : 'pending';
      } else {
        status = 'in_progress';
      }
    }

    steps.push({
      id: `fallback-worker-${i}`,
      title,
      status,
      phase: 'execute',
      worker: workerId,
    });
  }

  steps.push({
    id: 'fallback-verify',
    title:
      agent.semantic_plan?.tab_mode === 'code_workspace'
        ? 'Run workspace checks and verify output'
        : 'Verify findings and synthesize result',
    status: isDone
      ? 'done'
      : inVerify && agent.status === 'running'
      ? 'in_progress'
      : isFailed && inVerify
      ? 'failed'
      : 'pending',
    phase: 'verify',
    worker: maxAgents >= 4 ? 'Agent-D' : null,
  });

  return steps;
}

export function SwarmExecutionPlan({
  agent,
  steps: explicitSteps,
  compact = false,
  className,
}: SwarmExecutionPlanProps) {
  const steps = explicitSteps && explicitSteps.length > 0 ? explicitSteps : resolveAgentPlanSteps(agent);
  if (steps.length === 0) return null;

  return (
    <div
      className={cn(
        'rounded-xl border border-white/[0.08] bg-[#16181c]/95 shadow-[inset_0_1px_0_rgba(255,255,255,0.03)]',
        compact ? 'px-3 py-2.5' : 'px-4 py-3',
        className,
      )}
      role="region"
      aria-label="Execution plan"
    >
      <ul className={cn(compact ? 'space-y-1.5' : 'space-y-2')}>
        {steps.map((step) => {
          const isDone = step.status === 'done';
          const isActive = step.status === 'in_progress';
          const isFailed = step.status === 'failed';
          const isMuted = step.status === 'cancelled' || step.status === 'skipped';

          return (
            <li
              key={step.id}
              title={
                step.worker || step.detail
                  ? [step.worker, step.detail].filter(Boolean).join(' · ')
                  : undefined
              }
              className={cn(
                'flex items-center gap-2.5 leading-[1.35]',
                compact ? 'text-[12px]' : 'text-[13px]',
              )}
            >
              <StepStatusIcon status={step.status} />
              <span
                className={cn(
                  'min-w-0 flex-1 truncate transition-colors duration-150',
                  isDone && 'text-white/40 font-normal',
                  isActive && 'text-[#f3f5f8] font-medium',
                  !isDone && !isActive && !isFailed && !isMuted && 'text-white/75 font-normal',
                  isFailed && 'text-[#ff6961]/90 font-medium',
                  isMuted && 'text-white/35 line-through',
                )}
              >
                {step.title}
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
