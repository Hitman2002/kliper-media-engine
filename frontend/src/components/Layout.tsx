import { useEffect, useState } from 'react';
import { NavLink, Outlet } from 'react-router-dom';
import { useEngine } from '../state/engine';
import { MockNotice } from './ui';

export const MONITORING = [
  ['cpu', 'CPU'],
  ['ram', 'RAM'],
  ['gpu', 'GPU'],
  ['disk', 'Disk'],
  ['network', 'Mreža'],
  ['srt', 'SRT statistika'],
  ['sessions', 'Aktivne sesije'],
  ['alerts', 'Greške i upozorenja'],
  ['health', 'System health'],
  ['audit', 'Audit log'],
] as const;

function useTheme() {
  const [theme, setTheme] = useState(() => localStorage.getItem('kliper.theme') ?? 'dark');
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('kliper.theme', theme);
  }, [theme]);
  return [theme, () => setTheme(theme === 'dark' ? 'light' : 'dark')] as const;
}

export function ThemeButton() {
  const [theme, toggle] = useTheme();
  return <button onClick={toggle}>{theme === 'dark' ? 'Svetla tema' : 'Tamna tema'}</button>;
}

export function Layout() {
  const { demo, channels, disconnect } = useEngine();
  return (
    <div className="shell">
      <nav className="sidebar" aria-label="Glavna navigacija">
        <p className="brand">
          KLIPER <span>Media Engine</span>
        </p>
        <NavLink to="/" end>
          Pregled
        </NavLink>
        <NavLink to="/channels">Kanali</NavLink>
        <NavLink to="/dvr">DVR</NavLink>
        <p className="nav-group">Monitoring</p>
        {MONITORING.map(([path, label]) => (
          <NavLink key={path} to={`/monitoring/${path}`}>
            {label}
          </NavLink>
        ))}
      </nav>
      <div className="main">
        <div className="topbar">
          <span className={`mode mode-${demo ? 'demo' : 'api'}`}>
            {demo ? 'DEMO REŽIM' : 'REST API'}
          </span>
          <span className="muted" role="status">
            {channels.updatedAt
              ? `Ažurirano ${new Date(channels.updatedAt).toLocaleTimeString('sr-Latn-RS')}`
              : 'Učitavanje…'}
          </span>
          <span className="spacer" />
          <ThemeButton />
          <button onClick={disconnect}>Odjava</button>
        </div>
        {demo && (
          <MockNotice>Svi kanali, statusi i merenja na ovim stranicama su izmišljeni.</MockNotice>
        )}
        {channels.stale && (
          <p className="notice notice-critical" role="alert">
            Osvežavanje nije uspelo: {channels.error} Prikazani podaci nisu aktuelni; upravljanje je
            onemogućeno.
          </p>
        )}
        <main>
          <Outlet />
        </main>
      </div>
    </div>
  );
}
