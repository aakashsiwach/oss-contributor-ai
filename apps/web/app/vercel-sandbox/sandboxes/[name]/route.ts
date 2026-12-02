import { NextRequest, NextResponse } from "next/server";
import { handleGetSandbox } from "../../_lib/adapter";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(
  request: NextRequest,
  context: { params: Promise<{ name: string }> },
) {
  const { name } = await context.params;
  const res = await handleGetSandbox(request, name);
  return NextResponse.json(res.body, { status: res.status });
}
