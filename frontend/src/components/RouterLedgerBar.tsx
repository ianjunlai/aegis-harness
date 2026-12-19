import { Activity, ArrowUpRight, Cpu, Database, Layers } from "lucide-react";
import type { RouterLedgerSnapshot, StreamEvent } from "../types/events";

interface RouterLedgerBarProps {
  ledger: RouterLedgerSnapshot;
  compactionCount: number;
  messageCount: number;
  events: StreamEvent[];
}

const PROVIDER_COLORS: Record<string, string> = {
  cloud_primary: "bg-sky-500",
  cloud_fast: "bg-emerald-500",
  local_coder: "bg-violet-500",
};

export function RouterLedgerBar({
  ledger,
  compactionCount,
  messageCount,
  events,
}: RouterLedgerBarProps) {
  const providerEntries = Object.entries(ledger.by_provider);
  const roleEntries = Object.entries(ledger.by_role);

  const totalInputTokens = providerEntries.reduce(
    (sum, [, stats]) => sum + stats.input_tokens,
    0
  );
  const totalOutputTokens = providerEntries.reduce(
    (sum, [, stats]) => sum + stats.output_tokens,
    0
  );
  const totalProviderErrors = providerEntries.reduce(
    (sum, [, stats]) => sum + stats.errors,
    0
  );

  // Count workflow journal cache replays observed in workflow_progress events
  const cacheHits = events.reduce((count, ev) => {
    if (ev.type !== "workflow_progress") return count;
    const progress = ev.progress as Record<string, unknown> | undefined;
    return progress?.type === "workflow_agent" && progress?.status === "cached"
      ? count + 1
      : count;
  }, 0);

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-4">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <div className="rounded-lg border border-slate-800/80 bg-slate-950/60 px-3 py-2.5">
          <div className="flex items-center gap-1.5 text-xs text-slate-400">
            <Activity className="h-3.5 w-3.5 text-sky-400" />
            <span>Model Calls</span>
          </div>
          <div className="mt-1 flex items-baseline gap-2">
            <span className="text-xl font-semibold text-slate-100">
              {ledger.total_calls}
            </span>
            {totalProviderErrors > 0 && (
              <span className="text-xs text-rose-400">
                {totalProviderErrors} err
              </span>
            )}
          </div>
        </div>

        <div className="rounded-lg border border-slate-800/80 bg-slate-950/60 px-3 py-2.5">
          <div className="flex items-center gap-1.5 text-xs text-slate-400">
            <ArrowUpRight className="h-3.5 w-3.5 text-amber-400" />
            <span>Escalations</span>
          </div>
          <div className="mt-1 text-xl font-semibold text-slate-100">
            {ledger.fallback_count}
          </div>
        </div>

        <div className="rounded-lg border border-slate-800/80 bg-slate-950/60 px-3 py-2.5">
          <div className="flex items-center gap-1.5 text-xs text-slate-400">
            <Cpu className="h-3.5 w-3.5 text-emerald-400" />
            <span>Tokens (In / Out)</span>
          </div>
          <div className="mt-1 text-sm font-semibold text-slate-100">
            {totalInputTokens.toLocaleString()} /{" "}
            {totalOutputTokens.toLocaleString()}
          </div>
        </div>

        <div className="rounded-lg border border-slate-800/80 bg-slate-950/60 px-3 py-2.5">
          <div className="flex items-center gap-1.5 text-xs text-slate-400">
            <Database className="h-3.5 w-3.5 text-violet-400" />
            <span>Journal Cache Hits</span>
          </div>
          <div className="mt-1 text-xl font-semibold text-slate-100">
            {cacheHits}
          </div>
        </div>

        <div className="rounded-lg border border-slate-800/80 bg-slate-950/60 px-3 py-2.5">
          <div className="flex items-center gap-1.5 text-xs text-slate-400">
            <Layers className="h-3.5 w-3.5 text-cyan-400" />
            <span>Context / Compact</span>
          </div>
          <div className="mt-1 text-sm font-semibold text-slate-100">
            {messageCount} msgs · {compactionCount}x
          </div>
        </div>
      </div>

      {/* Provider tier share bar */}
      <div className="mt-3 flex flex-col gap-2 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex-1">
          <div className="flex h-2 w-full overflow-hidden rounded-full bg-slate-800">
            {ledger.total_calls > 0 &&
              providerEntries.map(([provider, stats]) => {
                const pct = (stats.calls / ledger.total_calls) * 100;
                const barClass = PROVIDER_COLORS[provider] ?? "bg-slate-500";
                return (
                  <div
                    key={provider}
                    className={`${barClass} transition-all`}
                    style={{ width: `${pct}%` }}
                    title={`${provider}: ${stats.calls} calls`}
                  />
                );
              })}
          </div>
          <div className="mt-1.5 flex flex-wrap gap-3 text-xs text-slate-400">
            {providerEntries.length === 0 ? (
              <span>No provider dispatches recorded yet.</span>
            ) : (
              providerEntries.map(([provider, stats]) => {
                const dotClass = PROVIDER_COLORS[provider] ?? "bg-slate-500";
                return (
                  <span key={provider} className="inline-flex items-center gap-1.5">
                    <span className={`h-2 w-2 rounded-full ${dotClass}`} />
                    <span className="font-mono text-slate-300">{provider}</span>
                    <span>
                      {stats.calls} call{stats.calls === 1 ? "" : "s"}
                    </span>
                  </span>
                );
              })
            )}
          </div>
        </div>

        {roleEntries.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {roleEntries.map(([role, count]) => (
              <span
                key={role}
                className="rounded-md border border-slate-700/80 bg-slate-950/70 px-2 py-0.5 font-mono text-[11px] text-slate-300"
              >
                {role}: {count}
              </span>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}