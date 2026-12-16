import { createContext, useState, useEffect, useLayoutEffect, useMemo, useCallback, useContext } from 'react';

export const ThemeContext = createContext({
  theme: 'dark',
  toggleTheme: () => {},
  acquireForcedDark: () => () => {},
});

const THEME_KEY = 'sxp_theme';

function readStoredTheme() {
  try {
    const stored = localStorage.getItem(THEME_KEY);
    return stored === 'light' || stored === 'dark' ? stored : 'dark';
  } catch {
    return 'dark';
  }
}

function applyTheme(theme) {
  const root = document.documentElement;
  root.classList.toggle('dark', theme === 'dark');
  root.classList.toggle('light', theme === 'light');
  root.style.colorScheme = theme;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', theme === 'dark' ? '#0f1623' : '#f1f3f8');
}

export function ThemeProvider({ children }) {
  const [theme, setTheme] = useState(readStoredTheme);
  // Number of mounted pages that require the dark theme (landing, auth).
  const [forcedDarkCount, setForcedDarkCount] = useState(0);

  const effectiveTheme = forcedDarkCount > 0 ? 'dark' : theme;

  // Layout effect so the correct class is applied before the browser paints.
  useLayoutEffect(() => {
    applyTheme(effectiveTheme);
  }, [effectiveTheme]);

  useEffect(() => {
    try {
      localStorage.setItem(THEME_KEY, theme);
    } catch {
      // Storage unavailable (private mode); theme still works for this session.
    }
  }, [theme]);

  const toggleTheme = useCallback(() => {
    setTheme(t => (t === 'dark' ? 'light' : 'dark'));
  }, []);

  const acquireForcedDark = useCallback(() => {
    setForcedDarkCount(c => c + 1);
    return () => setForcedDarkCount(c => Math.max(0, c - 1));
  }, []);

  const value = useMemo(
    () => ({ theme, toggleTheme, acquireForcedDark }),
    [theme, toggleTheme, acquireForcedDark]
  );

  return (
    <ThemeContext.Provider value={value}>
      {children}
    </ThemeContext.Provider>
  );
}

/**
 * Keep the dark theme active while the calling component is mounted, without
 * changing the user's saved preference. Used by pages with a fixed dark design
 * (landing, login/register, OAuth callback).
 */
export function useForceDarkTheme() {
  const { acquireForcedDark } = useContext(ThemeContext);
  useLayoutEffect(() => acquireForcedDark(), [acquireForcedDark]);
}
