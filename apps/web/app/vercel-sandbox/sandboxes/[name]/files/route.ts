import { NextRequest, NextResponse } from "next/server";
import { handleFiles } from "../../../_lib/adapter";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

export async function POST(
  request: NextRequest,
  context: { params: Promise<{ name: string }> },
) {
  const { name } = await context.params;
  const res = await handleFiles(request, name);
  return NextResponse.json(res.body, { status: res.status });
}
