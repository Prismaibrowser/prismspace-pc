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
  const target = `${SWARM_URL}/api/decision-engine${suffix}${req.nextUrl.search}`;

  try {
    const body = req.method === 'GET' || req.method === 'HEAD' ? undefined : await req.arrayBuffer();
    const forwardHeaders: Record<string, string> = {
      'Content-Type': req.headers.get('content-type') || 'application/json',
    };
    const xFilename = req.headers.get('x-filename');
    if (xFilename) forwardHeaders['X-Filename'] = xFilename;
    const xModelName = req.headers.get('x-model-name');
    if (xModelName) forwardHeaders['X-Model-Name'] = xModelName;

    const res = await fetch(target, {
      method: req.method,
      headers: forwardHeaders,
      body,
      cache: 'no-store',
    });
    const text = await res.text();
    return new NextResponse(text, {
      status: res.status,
      headers: {
        'Content-Type': res.headers.get('content-type') || 'application/json',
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
