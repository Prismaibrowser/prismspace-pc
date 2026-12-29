/**
 * Copyright 2026 Prism AI Labs.
 * SPDX-License-Identifier: Apache-2.0
 */
import { NextRequest, NextResponse } from 'next/server';

export const dynamic = 'force-dynamic';

const SWARM_URL = process.env.HIVE_API_URL ?? 'http://localhost:7433';

async function proxy(req: NextRequest, params: Promise<{ slug?: string[] }>) {
  const { slug = [] } = await params;
  const suffix = slug.length > 0 ? `/${slug.join('/')}` : '';
  const target = `${SWARM_URL}/api/media${suffix}${req.nextUrl.search}`;

  try {
    const forwardHeaders: Record<string, string> = {};
    const ct = req.headers.get('content-type');
    if (ct) forwardHeaders['Content-Type'] = ct;
    const range = req.headers.get('range');
    if (range) forwardHeaders['Range'] = range;

    const body = req.method === 'GET' || req.method === 'HEAD' ? undefined : await req.arrayBuffer();
    const res = await fetch(target, {
      method: req.method,
      headers: forwardHeaders,
      body,
      cache: 'no-store',
    });

    const passthrough = new Headers();
    for (const key of ['content-type', 'content-length', 'content-range', 'accept-ranges', 'cache-control']) {
      const val = res.headers.get(key);
      if (val) passthrough.set(key, val);
    }

    return new NextResponse(res.body, {
      status: res.status,
      headers: passthrough,
    });
  } catch (err) {
    return NextResponse.json(
      { error: 'Agent Swarm media backend unavailable', detail: String(err) },
      { status: 503 },
    );
  }
}

export async function GET(req: NextRequest, ctx: { params: Promise<{ slug?: string[] }> }) {
  return proxy(req, ctx.params);
}

export async function POST(req: NextRequest, ctx: { params: Promise<{ slug?: string[] }> }) {
  return proxy(req, ctx.params);
}
