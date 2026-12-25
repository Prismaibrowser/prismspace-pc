/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
/**
 * app/api/agent-swarm/agents/[id]/browser/stream/route.ts
 * GET /api/agent-swarm/agents/:id/browser/stream
 *
 * Streams live Obscura CDP screencast frames and cursor telemetry via SSE.
 */
import { NextRequest } from 'next/server';

const SWARM_URL = process.env.HIVE_API_URL ?? 'http://localhost:7433';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

export async function GET(
  req: NextRequest,
  { params }: { params: Promise<{ id: string }> },
) {
  const { id } = await params;

  let upstream: Response;
  try {
    upstream = await fetch(`${SWARM_URL}/api/agents/${id}/browser/stream`, {
      headers: {
        Accept: 'text/event-stream',
        'Accept-Encoding': 'identity',
      },
      cache: 'no-store',
      signal: req.signal,
    });
  } catch {
    return new Response('data: {"error":"Agent Swarm backend unavailable"}\n\n', {
      status: 503,
      headers: { 'Content-Type': 'text/event-stream; charset=utf-8' },
    });
  }

  if (!upstream.ok || !upstream.body) {
    return new Response('data: {"error":"Browser stream unavailable"}\n\n', {
      status: upstream.status,
      headers: { 'Content-Type': 'text/event-stream; charset=utf-8' },
    });
  }

  const reader = upstream.body.getReader();
  const stream = new ReadableStream({
    async pull(controller) {
      try {
        const { done, value } = await reader.read();
        if (done) {
          controller.close();
          return;
        }
        if (value) {
          controller.enqueue(value);
        }
      } catch {
        try {
          controller.close();
        } catch {
          // already closed
        }
      }
    },
    cancel() {
      reader.cancel().catch(() => {});
    },
  });

  return new Response(stream, {
    status: upstream.status,
    headers: {
      'Content-Type': 'text/event-stream; charset=utf-8',
      'Cache-Control': 'no-cache, no-transform',
      Connection: 'keep-alive',
      'Content-Encoding': 'none',
      'X-Accel-Buffering': 'no',
    },
  });
}
