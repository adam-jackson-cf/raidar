import { Fragment } from 'react';
import { GateChips } from '@/components/GateChips';
import { FamilyPolicyMismatch } from '@/components/PolicyMismatchNotice';
import { RunHeader } from '@/components/RunHeader';
import { ScorecardPanel } from '@/components/ScorecardPanel';
import { RunQualityPanel } from '@/quality/components/RunQualityPanel';
import type { RunDetail as RunDetailData } from '@/api/types';

export function RunSummaryPanels({
  data,
  selectedSpanId,
  onSelectSpan,
}: {
  data: RunDetailData;
  selectedSpanId: string | null;
  onSelectSpan: (spanId: string | null) => void;
}) {
  return (
    <Fragment>
      <RunHeader run={data.run}>
        <GateChips spans={data.spans} onSelect={onSelectSpan} />
      </RunHeader>
      <FamilyPolicyMismatch problem={data.run.problem} />
      <ScorecardPanel spans={data.spans} selectedSpanId={selectedSpanId} onSelect={onSelectSpan} />
      <RunQualityPanel run={data.run} />
    </Fragment>
  );
}
