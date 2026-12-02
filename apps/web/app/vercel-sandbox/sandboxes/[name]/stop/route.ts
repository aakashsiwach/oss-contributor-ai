import { NextRequest, NextResponse } from "next/server";
import { handleStopSandbox } from "../../../_lib/adapter";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ name: string }> },
) {
  const { name } = await context.params;
  const res = await handleStopSandbox(request, name);
  return NextResponse.json(res.body, { status: res.status });
}
