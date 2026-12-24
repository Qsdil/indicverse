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

// The reader pages need a login, so they are not in the file of the public page.
const loadReader = () => import("./reader/ReaderRoutes");
const ReaderLayout = lazy(() => loadReader().then((module) => ({ default: module.ReaderLayout })));
const AskPage = lazy(() => loadReader().then((module) => ({ default: module.AskPage })));
const MyRulesPage = lazy(() => loadReader().then((module) => ({ default: module.MyRulesPage })));
const ReaderForge = lazy(() => loadReader().then((module) => ({ default: module.ReaderForge })));
const ReaderDraft = lazy(() => loadReader().then((module) => ({ default: module.ReaderDraft })));

function PageLoading() {
  return (
    <main>
      <Loading />
    </main>
  );
}

export const routes: RouteObject[] = [
  { element: <App />, children: [{ path: "/", element: <QuoteChecker /> }] },
  {
    element: (
      <Suspense fallback={<PageLoading />}>
        <ReaderLayout />
      </Suspense>
    ),
    errorElement: <RouteError />,
    children: [
      { path: "/ask", element: <AskPage /> },
      { path: "/my-rules", element: <MyRulesPage /> },
      { path: "/forge", element: <ReaderForge /> },
      { path: "/forge/:draftId", element: <ReaderDraft /> },
    ],
  },
  {
    path: "/staff/*",
    element: (
      <Suspense fallback={<PageLoading />}>
        <StaffRoutes />
      </Suspense>
    ),
    errorElement: <RouteError />,
  },
];
