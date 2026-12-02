import { NextRequest, NextResponse } from "next/server";
import { handleHealth } from "../_lib/adapter";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function GET(request: NextRequest) {
  const res = await handleHealth(request);
  return NextResponse.json(res.body, { status: res.status });
}
