import { lazy, Suspense } from "react";
import type { RouteObject } from "react-router";
import { App } from "./App";
import { Loading } from "./components/Loading";
import { RouteError } from "./components/RouteError";
import { QuoteChecker } from "./pages/QuoteChecker";

// The staff pages are in their own file, so that the public page stays small.
const StaffRoutes = lazy(() =>
  import("./staff/StaffRoutes").then((module) => ({ default: module.StaffRoutes })),
);

export const routes: RouteObject[] = [
  { element: <App />, children: [{ path: "/", element: <QuoteChecker /> }] },
  {
    path: "/staff/*",
    element: (
      <Suspense
        fallback={
          <main>
            <Loading />
          </main>
        }
      >
        <StaffRoutes />
      </Suspense>
    ),
    errorElement: <RouteError />,
  },
];
