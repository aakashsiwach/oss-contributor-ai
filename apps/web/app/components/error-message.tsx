import { readableError } from "../lib/trace";

/** A readable error sentence, with the raw backend text kept in a disclosure. */
export default function ErrorMessage({ error, className }: { error: string | null | undefined; className?: string }) {
  const readable = readableError(error);
  if (!readable) return null;
  return (
    <span className={className ? `readable-error ${className}` : "readable-error"}>
      <span>{readable.message}</span>
      {readable.raw ? (
        <details className="raw-error">
          <summary>Technical details</summary>
          <code>{readable.raw}</code>
        </details>
      ) : null}
    </span>
  );
}
