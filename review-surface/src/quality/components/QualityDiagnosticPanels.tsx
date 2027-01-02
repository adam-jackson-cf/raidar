import { Fragment } from 'react';
import { C } from '@/presentation/colors';
import { Distributions } from '@/quality/components/Distributions';
import { HeadToHeadScatter } from '@/quality/components/HeadToHeadScatter';
import { SensitivityPanel } from '@/quality/components/SensitivityPanel';
import type { ProblemQuality } from '@/quality/types';

export function QualityDiagnosticPanels({ problem }: { problem: ProblemQuality }) {
  return (
    <Fragment>
      <section className="py-4" style={{ borderTop: `1px solid ${C.border}` }} data-testid="quality-distributions" aria-label="Distributions">
        <h3 className="mb-2 text-xs font-semibold" style={{ color: C.fg4 }}>
          Distributions
        </h3>
        <Distributions distributions={problem.distributions} arms={problem.arms} />
      </section>
      <section className="py-4" style={{ borderTop: `1px solid ${C.border}` }} data-testid="quality-h2h" aria-label="Head-to-head by checkpoint">
        <h3 className="mb-2 text-xs font-semibold" style={{ color: C.fg4 }}>
          Head-to-head by checkpoint
        </h3>
        <HeadToHeadScatter headToHead={problem.head_to_head} />
      </section>
      <section className="py-4" style={{ borderTop: `1px solid ${C.border}` }} data-testid="quality-sensitivity" aria-label="Score sensitivity">
        <h3 className="mb-2 text-xs font-semibold" style={{ color: C.fg4 }}>
          Score sensitivity
        </h3>
        <SensitivityPanel sensitivity={problem.sensitivity} />
      </section>
    </Fragment>
  );
}
