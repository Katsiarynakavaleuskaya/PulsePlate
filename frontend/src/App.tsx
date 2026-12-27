import { Suspense } from "react";
import { useTranslation } from "react-i18next";
import { BrowserRouter, Link, Routes, Route, useLocation } from "react-router-dom";
import TabBar from "./components/TabBar";
import { Toaster, OfflineIndicator } from "./components/ui";
import { ErrorBoundary } from "./components/ui/ErrorBoundary";
import { Button, buttonClasses } from "./components/ui/Button";
import { AuthProvider } from "./auth/AuthContext";
import { RequireKey } from "./auth/RequireKey";
import { SettingsProvider } from "./lib/settings";
import { routes } from "./config/routes";
import NotFound from "./components/NotFound";
import { getAppShellClass } from "./components/TabBar.helpers";

const routePanel =
  "mx-auto flex min-h-[40vh] max-w-lg flex-col justify-center gap-4 rounded-xl bg-[var(--color-surface)] p-6 text-center text-[var(--color-text)]";

function RouteError() {
  const { pathname } = useLocation();
  const { t } = useTranslation();
  return (
    <div className={routePanel}>
      <p role="alert">{t("route.error")}</p>
      <Button variant="secondary" onClick={() => window.location.reload()}>
        {t("route.reload")}
      </Button>
      {pathname !== "/bmi" && (
        <Link to="/bmi" className={buttonClasses({ variant: "ghost", className: "underline" })}>
          {t("bmiCalculate.title")}
        </Link>
      )}
    </div>
  );
}

function RouteLoading() {
  const { t } = useTranslation();
  return (
    <div role="status" className={routePanel}>
      {t("route.loading")}
    </div>
  );
}

function AppContent() {
  const location = useLocation();

  // Derive tab bar visibility from route configuration
  const currentRoute = routes.find(route => route.path === location.pathname);
  const showTabBar = !currentRoute?.hideTabBar;

  const renderRoute = (route: typeof routes[0]) => {
    const Component = route.component;
    if (!Component) {
      console.error(`Missing component for route: ${route.path}`);
      return (
        <Route
          key={route.path}
          path={route.path}
          element={<NotFound />}
        />
      );
    }
    const element = (
      <ErrorBoundary key={route.path} fallback={<RouteError />}>
        <Suspense fallback={<RouteLoading />}>
          <Component />
        </Suspense>
      </ErrorBoundary>
    );

    return (
      <Route
        key={route.path}
        path={route.path}
        element={route.requiresAuth ? <RequireKey>{element}</RequireKey> : element}
      />
    );
  };

  return (
    <div className={getAppShellClass(showTabBar)} data-testid="app-shell">
      <Routes>
        {routes.map(renderRoute)}
      </Routes>
      {showTabBar && <TabBar />}
    </div>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <SettingsProvider>
          <AppContent />
          <OfflineIndicator />
          <Toaster />
        </SettingsProvider>
      </AuthProvider>
    </BrowserRouter>
  );
}
