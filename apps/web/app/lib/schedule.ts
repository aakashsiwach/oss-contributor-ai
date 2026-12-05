/** Human-readable formatting for schedules and resource usage in Settings. */

function pad(value: number): string {
  return String(value).padStart(2, "0");
}

/** "Daily at 09:00 UTC (14:30 IST)". The local part uses the viewer's time zone. */
function atTime(hour: number, minute: number, timeZone?: string): string {
  const utc = `${pad(hour)}:${pad(minute)} UTC`;
  try {
    const date = new Date(Date.UTC(2026, 0, 15, hour, minute));
    const parts = new Intl.DateTimeFormat("en-GB", {
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
      timeZone,
      timeZoneName: "short",
    }).formatToParts(date);
    const local = `${parts.find((p) => p.type === "hour")?.value}:${parts.find((p) => p.type === "minute")?.value}`;
    const zone = parts.find((p) => p.type === "timeZoneName")?.value ?? "";
    if (!zone || /^(UTC|GMT)$/.test(zone)) return utc;
    // en-GB renders India as "GMT+5:30"; prefer a familiar abbreviation where we can.
    const label = zone === "GMT+5:30" ? "IST" : zone;
    return `${utc} (${local} ${label})`;
  } catch {
    return utc;
  }
}

const WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

function int(field: string, min: number, max: number): number | null {
  if (!/^\d+$/.test(field)) return null;
  const value = Number(field);
  return value >= min && value <= max ? value : null;
}

/**
 * Describe the cron shapes the scheduler UI produces. Unrecognised expressions are
 * returned verbatim so nothing is ever misdescribed.
 */
export function describeCron(expression: string, timeZone?: string): string {
  const fields = expression.trim().split(/\s+/);
  if (fields.length !== 5) return expression.trim();
  const [minute, hour, dayOfMonth, month, dayOfWeek] = fields;
  const everyMinutes = minute.match(/^\*\/(\d+)$/);
  if (everyMinutes && hour === "*" && dayOfMonth === "*" && month === "*" && dayOfWeek === "*") {
    const n = Number(everyMinutes[1]);
    return n === 1 ? "Every minute" : `Every ${n} minutes`;
  }
  const m = int(minute, 0, 59);
  if (m !== null && hour === "*" && dayOfMonth === "*" && month === "*" && dayOfWeek === "*") {
    return `Hourly at ${pad(m)} minutes past the hour`;
  }
  const h = int(hour, 0, 23);
  if (m === null || h === null || month !== "*") return expression.trim();
  if (dayOfMonth === "*" && dayOfWeek === "*") return `Daily at ${atTime(h, m, timeZone)}`;
  if (dayOfMonth === "*" && dayOfWeek === "1-5") return `Weekdays at ${atTime(h, m, timeZone)}`;
  const weekday = int(dayOfWeek, 0, 7);
  if (dayOfMonth === "*" && weekday !== null) return `Every ${WEEKDAYS[weekday % 7]} at ${atTime(h, m, timeZone)}`;
  const day = int(dayOfMonth, 1, 31);
  if (day !== null && dayOfWeek === "*") return `Monthly on day ${day} at ${atTime(h, m, timeZone)}`;
  return expression.trim();
}

/** Compact duration for CPU budgets: "12 s", "3.5 min", "0 h", "1.2 h". */
export function formatCpuTime(ms: number): string {
  if (!Number.isFinite(ms) || ms <= 0) return "0 h";
  const seconds = ms / 1000;
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const minutes = seconds / 60;
  if (minutes < 60) return `${Number(minutes.toFixed(minutes < 10 ? 1 : 0))} min`;
  const hours = minutes / 60;
  return `${Number(hours.toFixed(hours < 10 ? 1 : 0))} h`;
}

/** Background job status in words that don't imply the contribution itself succeeded. */
export function jobStatusLabel(status: string): string {
  switch (status) {
    case "succeeded":
      return "ran";
    case "failed":
      return "job failed";
    case "dead_letter":
      return "gave up after retries";
    default:
      return status.replaceAll("_", " ");
  }
}
