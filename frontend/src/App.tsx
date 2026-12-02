import { createBrowserRouter, RouterProvider } from "react-router-dom";
import { RequireAuth } from "./components/auth/RequireAuth";
import { AppShell } from "./components/layout/AppShell";
import { LoginPage } from "./pages/LoginPage";

const router = createBrowserRouter([
  { path: "/login", element: <LoginPage /> },
  {
    path: "/",
    element: (
      <RequireAuth>
        <AppShell />
      </RequireAuth>
    ),
    children: [
      {
        index: true,
        lazy: async () => ({ Component: (await import("./pages/FeedPage")).FeedPage }),
      },
      {
        path: "workspace",
        lazy: async () => ({ Component: (await import("./pages/WorkspacePage")).WorkspacePage }),
      },
      {
        path: "analytics",
        lazy: async () => ({ Component: (await import("./pages/AnalyticsPage")).AnalyticsPage }),
      },
    ],
  },
]);

export function App() {
  return <RouterProvider router={router} />;
}
