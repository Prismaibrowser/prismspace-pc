/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
import { NextRequest, NextResponse } from 'next/server';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

const SWARM_URL = process.env.HIVE_API_URL ?? 'http://localhost:7433';

async function proxyDocuments(
  req: NextRequest,
  params: Promise<{ id: string; slug?: string[] }>,
) {
  const { id, slug = [] } = await params;
  const suffix = slug.length > 0 ? `/${slug.join('/')}` : '';
  const target = `${SWARM_URL}/api/agents/${encodeURIComponent(id)}/documents${suffix}${req.nextUrl.search}`;
  const isStream = slug[0] === 'stream';

  try {
    const body = req.method === 'GET' || req.method === 'HEAD' ? undefined : await req.arrayBuffer();
    const upstream = await fetch(target, {
      method: req.method,
      headers: {
        ...(isStream
          ? { Accept: 'text/event-stream', 'Accept-Encoding': 'identity' }
          : { 'Content-Type': req.headers.get('content-type') || 'application/json' }),
      },
      body,
      cache: 'no-store',
      signal: req.signal,
    });

    if (isStream) {
      if (!upstream.ok || !upstream.body) {
        return new Response('data: {"error":"Document stream unavailable"}\n\n', {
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
            if (value) controller.enqueue(value);
          } catch {
            controller.close();
          }
        },
        cancel() {
          void reader.cancel().catch(() => undefined);
        },
      });
      return new Response(stream, {
        headers: {
          'Content-Type': 'text/event-stream; charset=utf-8',
          'Cache-Control': 'no-cache, no-transform',
          Connection: 'keep-alive',
          'Content-Encoding': 'none',
          'X-Accel-Buffering': 'no',
        },
      });
    }

    const bytes = await upstream.arrayBuffer();
    const headers = new Headers();
    const ct = upstream.headers.get('content-type');
    if (ct) headers.set('Content-Type', ct);
    const cd = upstream.headers.get('content-disposition');
    if (cd) headers.set('Content-Disposition', cd);
    return new NextResponse(bytes, {
      status: upstream.status,
      headers,
    });
  } catch (err) {
    return NextResponse.json(
      { error: 'Agent Swarm backend unavailable', detail: String(err) },
      { status: 503 },
    );
  }
}

export async function GET(
  req: NextRequest,
  ctx: { params: Promise<{ id: string; slug?: string[] }> },
) {
  return proxyDocuments(req, ctx.params);
}

export async function POST(
  req: NextRequest,
  ctx: { params: Promise<{ id: string; slug?: string[] }> },
) {
  return proxyDocuments(req, ctx.params);
}
