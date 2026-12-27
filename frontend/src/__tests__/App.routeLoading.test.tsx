import type { ReactNode } from "react";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useLocation } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import App from "../App";

const { session, requested, profile, finishProfile } = vi.hoisted(() => {
  let finishProfile!: () => void;
  const profile = new Promise<void>((resolve) => { finishProfile = resolve; });
  return {
    session: { isLoading: false, isAuthenticated: false },
    requested: vi.fn(),
    profile,
    finishProfile,
  };
});

let startPath: string;
vi.mock("react-router-dom", async (importOriginal) => {
  const router = await importOriginal<typeof import("react-router-dom")>();
  return {
    ...router,
    BrowserRouter: ({ children }: { children: ReactNode }) => (
      <router.MemoryRouter initialEntries={[startPath]}>{children}</router.MemoryRouter>
    ),
  };
});

vi.mock("../auth/AuthContext", () => ({
  AuthProvider: ({ children }: { children: ReactNode }) => <>{children}</>,
  useAuth: () => session,
}));
vi.mock("../pages/Onboarding/EnterKey", () => ({
  default: function EnterKey() {
    const { state } = useLocation();
    return <p>Sign in for {state.from.pathname}</p>;
  },
}));
vi.mock("../pages/Plate", () => {
  requested("/plate");
  return { default: () => <p>Plate content</p> };
});
vi.mock("../pages/Progress", () => {
  requested("/progress");
  return { default: () => <p>Progress content</p> };
});
vi.mock("../pages/Profile", async () => {
  await profile;
  return { default: () => <p>Profile content</p> };
});
vi.mock("../pages/NutritionSetup", () => {
  throw new Error("Unavailable setup chunk");
});
vi.mock("../pages/BMI/BMICalculatePage", () => ({
  default: () => <p>Free BMI content</p>,
}));

afterEach(() => {
  session.isLoading = false;
  session.isAuthenticated = false;
  vi.restoreAllMocks();
});

describe("route loading", () => {
  it.each([
    ["ru", "Загрузка страницы…", "Не удалось загрузить страницу", "Обновить страницу"],
    ["es", "Cargando página…", "No se pudo cargar esta página", "Actualizar página"],
  ])("localizes pending and recovery messages in %s", (lng, loading, error, reload) => {
    expect(i18n.t("route.loading", { lng })).toBe(loading);
    expect(i18n.t("route.error", { lng })).toContain(error);
    expect(i18n.t("route.reload", { lng })).toBe(reload);
  });

  it("keeps the tabs mounted until the requested page arrives", async () => {
    startPath = "/profile";
    render(<App />);
    const tabs = screen.getByRole("tablist");
    expect(screen.getByRole("status")).toHaveTextContent("Loading page…");
    await act(async () => { finishProfile(); });
    expect(await screen.findByText("Profile content")).toBeVisible();
    expect(screen.getByRole("tablist")).toBe(tabs);
    expect(screen.queryByText("Loading page…")).not.toBeInTheDocument();
  });

  it("offers manual recovery and a working BMI exit when a hidden-tab page fails", async () => {
    const user = userEvent.setup();
    const error = vi.spyOn(console, "error").mockImplementation(() => undefined);
    startPath = "/setup";
    render(<App />);
    expect(await screen.findByRole("alert")).toHaveTextContent("We couldn’t load this page");
    expect(error).toHaveBeenCalled();
    expect(screen.queryByRole("tablist")).not.toBeInTheDocument();
    expect(window.location.reload).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Refresh page" }));
    expect(window.location.reload).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole("link", { name: "BMI Calculator" }));
    expect(await screen.findByText("Free BMI content")).toBeVisible();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it.each([
    ["/plate", "Plate content"],
    ["/progress", "Progress content"],
  ])("waits for access before importing %s", async (path, content) => {
    startPath = path;
    session.isLoading = true;
    const view = render(<App />);
    expect(screen.getByTestId("auth-bootstrap-state")).toBeVisible();
    expect(requested).not.toHaveBeenCalledWith(path);
    session.isLoading = false;
    view.rerender(<App />);
    expect(await screen.findByText(`Sign in for ${path}`)).toBeVisible();
    expect(requested).not.toHaveBeenCalledWith(path);
    view.unmount();

    session.isAuthenticated = true;
    render(<App />);
    expect(await screen.findByText(content)).toBeVisible();
    expect(requested).toHaveBeenCalledWith(path);
  });
});
