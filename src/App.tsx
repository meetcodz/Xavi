import { useEffect, useState } from 'react';
import { OverlayView } from './views/OverlayView';
import { PrepView } from './views/PrepView';

export default function App() {
  const [route, setRoute] = useState(() => window.location.hash);

  useEffect(() => {
    const onHash = () => setRoute(window.location.hash);
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  if (route.includes('overlay')) {
    return <OverlayView />;
  }
  return <PrepView />;
}
