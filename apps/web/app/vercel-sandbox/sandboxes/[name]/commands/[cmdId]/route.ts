import { NextRequest, NextResponse } from "next/server";
import { handleCancelCommand, handleGetCommandStatus } from "../../../../_lib/adapter";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(
  request: NextRequest,
  context: { params: Promise<{ name: string; cmdId: string }> },
) {
  const { name, cmdId } = await context.params;
  const res = await handleGetCommandStatus(request, name, cmdId);
  return NextResponse.json(res.body, { status: res.status });
}

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ name: string; cmdId: string }> },
) {
  const { name, cmdId } = await context.params;
  const res = await handleCancelCommand(request, name, cmdId);
  return NextResponse.json(res.body, { status: res.status });
}
