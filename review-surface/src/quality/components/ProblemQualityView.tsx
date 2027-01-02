import { useEffect, useRef } from 'react';
import { Link } from 'react-router-dom';
import { FamilyPolicyMismatch } from '@/components/PolicyMismatchNotice';
import { C } from '@/presentation/colors';
import { ArmLegend, ComponentCurves } from '@/quality/components/ComponentCurves';
import { PairedDeltaTable } from '@/quality/components/PairedDeltaTable';
import { QualityDiagnosticPanels } from '@/quality/components/QualityDiagnosticPanels';
import { StatusBadge } from '@/quality/components/QualityStrip';
import { POLICY_SOURCE_TITLE, fmtComponent } from '@/quality/format';
import type { ProblemQuality, QualityExperiment, QualityRunSummary } from '@/quality/types';

function TrialList({ runs }: { runs: QualityRunSummary[] }) {
  return (
    <table aria-label="Quality trials" className="w-full border-collapse text-left" data-testid="quality-trials">
      <thead>
        <tr style={{ borderBottom: `1px solid ${C.border}` }}>
          {['Trial', 'Arm', 'Attempt', 'Job', 'S'].map((heading) => (
            <th key={heading} className="px-2 py-1 text-[10px] font-medium" style={{ color: C.fg1 }}>
              {heading}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {runs.map((run) => (
          <tr key={run.id} style={{ borderBottom: `1px solid ${C.rowBorder}` }}>
            <td className="px-2 py-1 text-[11px]">
              <Link to={`/quality/runs/${encodeURIComponent(run.id)}`} className="q-focus underline-offset-2 hover:underline" style={{ color: C.accent }}>
                {run.trial}
              </Link>
              {!run.valid && <span className="ml-2 text-[10px]" style={{ color: C.orange }}>invalid</span>}
              {run.truncated_to != null && (
                <span className="ml-2 text-[10px]" style={{ color: C.orange }}>
                  truncated to {run.truncated_to}
                </span>
              )}
            </td>
            <td className="px-2 py-1 text-[11px]" style={{ color: C.fg2 }}>
              {run.arm}
            </td>
            <td className="num px-2 py-1 text-[11px]" style={{ color: C.fg2 }}>
              {run.attempt}
            </td>
            <td className="px-2 py-1 text-[11px]" style={{ color: C.fg1 }}>
              {run.job}
            </td>
            <td className="px-2 py-1 text-[11px]" style={{ color: C.fg3 }}>
              {run.score.status === 'ok' ? fmtComponent('S', run.score.value) : <StatusBadge cell={run.score} />}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function ProblemQualityView({
  problem,
  runs,
  experiments,
  focused,
}: {
  problem: ProblemQuality;
  runs: QualityRunSummary[];
  experiments: QualityExperiment[];
  focused: boolean;
}) {
  const members = runs.filter((run) => problem.run_ids.includes(run.id));
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    if (focused) ref.current?.scrollIntoView({ block: 'start' });
  }, [focused]);
  const pairedTitle = `Paired Δ vs ${problem.baseline_arm ?? 'baseline'}`;
  return (
    <article
      ref={ref}
      className="mb-8 scroll-mt-2"
      data-testid="quality-problem"
      data-focused={focused || undefined}
      aria-label={problem.problem}
    >
      <header className="flex flex-wrap items-baseline gap-x-3 gap-y-1 pb-2">
        <h2 className="text-sm font-semibold" style={{ color: C.fg5 }}>
          {problem.problem}
        </h2>
        <span className="text-[11px]" style={{ color: C.fg1 }} title={POLICY_SOURCE_TITLE[problem.policy.source]}>
          {problem.policy.ref}
        </span>
        <span className="text-[11px]" style={{ color: C.fg1 }}>
          {problem.checkpoints.length} checkpoints
        </span>
        <span className="ml-auto">
          <ArmLegend arms={problem.arms} baseline={problem.baseline_arm} />
        </span>
      </header>
      <div className="mb-2">
        <FamilyPolicyMismatch problem={problem.problem} quality={experiments} />
      </div>
      {(problem.notes.length > 0 || problem.excluded.length > 0) && (
        <ul aria-label="Quality exclusions" className="mb-2 text-[10px]" style={{ color: C.orange }} data-testid="quality-exclusions">
          {problem.notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
          {problem.excluded.map((item) => (
            <li key={item} style={{ color: C.fg2 }}>
              Left out: {item}
            </li>
          ))}
        </ul>
      )}
      <section className="py-4" style={{ borderTop: `1px solid ${C.border}` }} data-testid="quality-curves" aria-label="Component curves">
        <h3 className="mb-2 text-xs font-semibold" style={{ color: C.fg4 }}>
          Component curves
        </h3>
        <ComponentCurves arms={problem.arms} curves={problem.curves} checkpoints={problem.checkpoints} />
      </section>
      <section className="py-4" style={{ borderTop: `1px solid ${C.border}` }} data-testid="quality-paired" aria-label={pairedTitle}>
        <h3 className="mb-2 text-xs font-semibold" style={{ color: C.fg4 }}>
          {pairedTitle}
        </h3>
        <PairedDeltaTable paired={problem.paired} baseline={problem.baseline_arm} arms={problem.arms} />
      </section>
      <QualityDiagnosticPanels problem={problem} />
      <section className="py-4" style={{ borderTop: `1px solid ${C.border}` }} data-testid="quality-trial-section" aria-label="Trials">
        <h3 className="mb-2 text-xs font-semibold" style={{ color: C.fg4 }}>
          Trials
        </h3>
        <TrialList runs={members} />
      </section>
    </article>
  );
}
