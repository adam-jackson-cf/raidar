import { BrowserRouter, Navigate, NavLink, Outlet, Route, Routes, useLocation } from 'react-router-dom';
import { lazy, Suspense, useEffect, useState } from 'react';
import { Crosshair, Moon, Sun } from 'lucide-react';
import { ExperimentsPage } from '@/pages/ExperimentsPage';
import { RunsPage } from '@/pages/RunsPage';
import { QualityPage } from '@/quality/QualityPage';
import { QualityRunPage } from '@/quality/QualityRunPage';
import { C } from '@/presentation/colors';

const WireframeExperimentsPage = lazy(() =>
  import('@/pages/WireframeExperimentsPage').then((mod) => ({ default: mod.WireframeExperimentsPage })),
);
const WireframeRunsPage = lazy(() =>
  import('@/pages/WireframeRunsPage').then((mod) => ({ default: mod.WireframeRunsPage })),
);
const THEME_STORAGE_KEY = 'raidar-theme';
const LEGACY_THEME_STORAGE_KEY = 'raidar-wireframe-theme';

function Layout() {
  const location = useLocation();
  const documentScroll = location.pathname === '/wireframe';
  const [theme, setTheme] = useState<'dark' | 'light'>(() => {
    if (typeof window === 'undefined') return 'dark';
    const stored =
      window.localStorage.getItem(THEME_STORAGE_KEY) ??
      window.localStorage.getItem(LEGACY_THEME_STORAGE_KEY);
    return stored === 'light' ? 'light' : 'dark';
  });

  useEffect(() => {
    window.localStorage.setItem(THEME_STORAGE_KEY, theme);
    document.documentElement.dataset.theme = theme;
  }, [theme]);

  return (
    <div className={`flex flex-col ${documentScroll ? 'min-h-screen' : 'h-screen'}`} data-theme={theme} style={{ background: C.bg }}>
      <header
        className={`flex flex-col px-4 pb-2 pt-3 ${documentScroll ? 'sticky top-0 z-40' : ''}`}
        style={{ borderBottom: `1px solid ${C.border}`, background: C.surface }}
      >
        <div className="flex items-baseline gap-5">
          <span className="flex items-center gap-1.5 text-sm font-semibold tracking-tight" style={{ color: C.fg5 }}>
            <Crosshair className="size-3.5" style={{ color: C.accent }} />
            Raidar
          </span>
          <nav className="flex items-center gap-3">
            <NavLink
              to="/"
              end
              className="text-xs transition"
              style={({ isActive }) => ({ color: isActive ? C.accent : C.fg1 })}
            >
              Experiments
            </NavLink>
            <NavLink
              to="/runs"
              className="text-xs transition"
              style={({ isActive }) => ({ color: isActive ? C.accent : C.fg1 })}
            >
              Trials
            </NavLink>
            <NavLink
              to="/quality"
              className="text-xs transition"
              style={({ isActive }) => ({ color: isActive ? C.accent : C.fg1 })}
            >
              Quality
            </NavLink>
          </nav>
          <button
            type="button"
            className="ml-auto inline-flex size-7 items-center justify-center rounded-md border transition hover:bg-white/10"
            style={{ borderColor: C.borderLight, color: C.fg3, background: C.elevated }}
            aria-label={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'}
            title={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'}
            onClick={() => setTheme((current) => (current === 'dark' ? 'light' : 'dark'))}
          >
            {theme === 'dark' ? <Sun className="size-3.5" /> : <Moon className="size-3.5" />}
          </button>
        </div>
        <span className="mt-0.5 text-[10px]" style={{ color: C.fg0 }}>
          Compare agents · Explain delivery · Trace failures
        </span>
      </header>
      <div className={`flex flex-1 flex-col ${documentScroll ? '' : 'min-h-0'}`}>
        <Outlet />
      </div>
    </div>
  );
}

export function AppRouter() {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<Layout />}>
          <Route path="/" element={<ExperimentsPage />} />
          <Route path="/runs" element={<RunsPage />} />
          <Route path="/runs/:runId" element={<RunsPage />} />
          <Route path="/quality" element={<QualityPage />} />
          <Route path="/quality/runs/:runId" element={<QualityRunPage />} />
          <Route
            path="wireframe"
            element={
              <Suspense fallback={null}>
                <WireframeExperimentsPage />
              </Suspense>
            }
          />
          <Route
            path="wireframe/runs"
            element={
              <Suspense fallback={null}>
                <WireframeRunsPage />
              </Suspense>
            }
          />
          <Route
            path="wireframe/runs/:runId"
            element={
              <Suspense fallback={null}>
                <WireframeRunsPage />
              </Suspense>
            }
          />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}
