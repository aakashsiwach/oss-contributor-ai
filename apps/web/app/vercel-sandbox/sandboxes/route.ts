import { NextRequest, NextResponse } from "next/server";
import { handleCreateSandbox } from "../_lib/adapter";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function POST(request: NextRequest) {
  const res = await handleCreateSandbox(request);
  return NextResponse.json(res.body, { status: res.status });
}
