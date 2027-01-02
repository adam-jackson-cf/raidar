import type { ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '@/api/client';
import { ArmMovement } from '@/components/ArmMovement';
import { FailurePatterns } from '@/components/FailurePatterns';
import { PolicyMismatchNotice, familyMismatch } from '@/components/PolicyMismatchNotice';
import { TradeoffScatter } from '@/components/TradeoffScatter';
import type { ExperimentRecord } from '@/api/types';

export function ProblemFamilySection({
  family,
  arms,
  children,
}: {
  family: string;
  arms: ExperimentRecord[];
  children: ReactNode;
}) {
  const runs = useQuery({ queryKey: ['runs'], queryFn: api.runs });
  const familyRunIds = new Set(arms.flatMap((exp) => exp.run_ids));
  const familyRuns = (runs.data ?? []).filter((run) => familyRunIds.has(run.id));
  return (
    <section id={`family-${family}`} aria-label={family} className="flex scroll-mt-4 flex-col gap-3">
      <PolicyMismatchNotice mismatch={familyMismatch(arms)} />
      {children}
      <div className="grid items-start gap-3 xl:grid-cols-2">
        <TradeoffScatter runs={familyRuns} />
        <FailurePatterns runs={familyRuns} />
      </div>
      <ArmMovement experiments={arms} />
    </section>
  );
}
