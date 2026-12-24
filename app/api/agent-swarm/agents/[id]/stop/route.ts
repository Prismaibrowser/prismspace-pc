/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * app/api/agent-swarm/agents/[id]/stop/route.ts
 * POST /api/agent-swarm/agents/:id/stop — stop an active or paused swarm run
 */
import { NextRequest, NextResponse } from 'next/server';

const SWARM_URL = process.env.HIVE_API_URL ?? 'http://localhost:7433';

export async function POST(
  _req: NextRequest,
  { params }: { params: Promise<{ id: string }> },
) {
  const { id } = await params;
  try {
    const res = await fetch(`${SWARM_URL}/api/agents/${id}/stop`, {
      method: 'POST',
    });
    const data = await res.json();
    return NextResponse.json(data, { status: res.status });
  } catch {
    return NextResponse.json({ error: 'Agent Swarm backend unavailable' }, { status: 503 });
  }
}

