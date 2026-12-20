import { useCallback, useState } from 'react';
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom';
import { Layout } from './components/Layout';
import { ChannelDetail, ChannelNew } from './pages/ChannelDetail';
import { Channels } from './pages/Channels';
import { Connect } from './pages/Connect';
import { Dashboard } from './pages/Dashboard';
import { Dvr } from './pages/Dvr';
import { Monitoring } from './pages/Monitoring';
import { EngineProvider } from './state/engine';
import { loadSession, saveSession, type Session } from './state/session';

export function AppRoutes() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Dashboard />} />
        <Route path="channels" element={<Channels />} />
        <Route path="channels/new" element={<ChannelNew />} />
        <Route path="channels/:id" element={<ChannelDetail />} />
        <Route path="dvr" element={<Dvr />} />
        <Route path="monitoring/:section" element={<Monitoring />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}

export function App() {
  const [session, setSession] = useState<Session | null>(loadSession);
  const [reason, setReason] = useState<string>();
  const connect = useCallback((next: Session) => {
    saveSession(next);
    setReason(undefined);
    setSession(next);
  }, []);
  const disconnect = useCallback((why?: string) => {
    saveSession(null);
    setReason(why);
    setSession(null);
  }, []);

  if (!session) return <Connect onConnect={connect} reason={reason} />;
  return (
    <BrowserRouter>
      <EngineProvider key={session.mode} session={session} onDisconnect={disconnect}>
        <AppRoutes />
      </EngineProvider>
    </BrowserRouter>
  );
}
