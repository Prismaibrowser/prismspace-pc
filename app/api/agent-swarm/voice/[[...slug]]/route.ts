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
  const target = `${SWARM_URL}/api/voice${suffix}${req.nextUrl.search}`;

  try {
    const body = req.method === 'GET' || req.method === 'HEAD' || req.method === 'DELETE'
      ? undefined
      : await req.arrayBuffer();
    const res = await fetch(target, {
      method: req.method,
      headers: {
        'Content-Type': req.headers.get('content-type') || 'application/json',
      },
      body,
      cache: 'no-store',
    });
    const buf = await res.arrayBuffer();
    return new NextResponse(buf, {
      status: res.status,
      headers: {
        'Content-Type': res.headers.get('content-type') || 'application/json',
        'Cache-Control': 'no-store',
      },
    });
  } catch (err) {
    return NextResponse.json(
      { error: 'Agent Swarm backend unavailable', detail: String(err) },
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

export async function DELETE(req: NextRequest, ctx: { params: Promise<{ slug?: string[] }> }) {
  return proxy(req, ctx.params);
}
