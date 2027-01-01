import { Suspense, lazy, useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  createBrowserRouter,
  Navigate,
  Outlet,
  RouterProvider,
  useLocation,
} from "react-router-dom";

import { setUnauthorizedHandler } from "./api/client";
import { AppShell } from "./components/AppShell";
import { BlockSkeleton, Skeleton } from "./components/Skeleton";
import { ForgotPasswordPage } from "./features/auth/ForgotPasswordPage";
import { LoginPage } from "./features/auth/LoginPage";
import { MfaSettingsPage } from "./features/auth/MfaSettingsPage";
import { PasswordPage } from "./features/auth/PasswordPage";
import { ResetPasswordPage } from "./features/auth/ResetPasswordPage";
import { RoutingKeyPage } from "./features/auth/RoutingKeyPage";
import { SignupConfirmPage } from "./features/auth/SignupConfirmPage";
import { SignupPage } from "./features/auth/SignupPage";
import { useMe } from "./features/auth/useAuth";
import { DashboardPage } from "./features/dashboard/DashboardPage";
import { CreationChecklistPage } from "./features/datasets/CreationChecklistPage";
import { DatasetDetailPage } from "./features/datasets/DatasetDetailPage";
import { DatasetDiffPage } from "./features/datasets/DatasetDiffPage";
import { DatasetLayout } from "./features/datasets/DatasetLayout";
import { FeedInfoPage } from "./features/datasets/FeedInfoPage";
import { ExportPage } from "./features/exports/ExportPage";
// 国土数値情報の取り込み機能は一時的に非表示（AppShell.tsx の NAV_ITEMS も参照）。
// 復活させる場合はこの import と下のルート定義を戻す。
// import { GisLayerImportsPage } from "./features/gis-layers/GisLayerImportsPage";
import { ImportPage } from "./features/imports/ImportPage";
import { NewGtfsWizard } from "./features/imports/NewGtfsWizard";
import { JobsPage } from "./features/jobs/JobsPage";
import { ManualPage } from "./features/manual/ManualPage";
import { AuditLogPage } from "./features/projects/AuditLogPage";
import { ProjectDetailPage } from "./features/projects/ProjectDetailPage";
import { FareDistancePage } from "./features/fares/FareDistancePage";
import { FareZonesPage } from "./features/fares/FareZonesPage";
import { FaresPage } from "./features/fares/FaresPage";
import { ReadingsPage } from "./features/readings/ReadingsPage";
import { CalendarEditorPage } from "./features/services/CalendarEditorPage";
import { MyTimetablePage } from "./features/timetable/MyTimetablePage";
import { StopTimetablePage } from "./features/timetable/StopTimetablePage";
import { TripEditorPage } from "./features/trips/TripEditorPage";
import { TableViewerPage } from "./features/tables/TableViewerPage";
import { UsersPage } from "./features/users/UsersPage";
import { ValidationPage } from "./features/validation/ValidationPage";
import { LandingPage } from "./features/landing/LandingPage";
import { NotFoundPage } from "./features/not-found/NotFoundPage";

/**
 * 地図画面は遅延読み込みにする。
 *
 * Leaflet と markercluster で 200KB 近くあり、地図を開かない利用者にまで
 * 初期表示で読ませる必要がない（設計書 C-4 / UI 設計 20章）。
 */
const MapPage = lazy(() =>
  import("./features/map/MapPage").then((module) => ({
    default: module.MapPage,
  })),
);

/** Shape Editor も Leaflet を使うため同様に遅延読み込みにする。 */
const ShapeEditorPage = lazy(() =>
  import("./features/shapes/ShapeEditorPage").then((module) => ({
    default: module.ShapeEditorPage,
  })),
);

/**
 * ルーティングと認証ガード。
 *
 * 401 を観測したらログイン画面へ送り、**元の場所を state に残す**。
 * セッション切れで作業中の画面へ戻れないと、業務ツールとして使いにくい。
 */

function RequireAuth() {
  const { data, isPending, isError } = useMe();
  const location = useLocation();

  if (isPending) {
    return <FullPageLoading />;
  }

  if (isError) {
    return (
      <FullPageMessage message="サーバに接続できません。ネットワークとサーバの状態を確認してください。" />
    );
  }

  if (data === null) {
    return (
      <Navigate
        to="/login"
        replace
        state={{ from: `${location.pathname}${location.search}${location.hash}` }}
      />
    );
  }

  return <Outlet />;
}

function RedirectIfAuthenticated() {
  const { data, isPending } = useMe();

  if (isPending) {
    return <FullPageLoading />;
  }

  if (data !== null) {
    return <Navigate to="/dashboard" replace />;
  }

  return <Outlet />;
}

function FullPageMessage({ message }: { message: string }) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4 dark:bg-slate-950">
      <p className="text-sm text-slate-600 dark:text-slate-400">{message}</p>
    </div>
  );
}

function FullPageLoading() {
  return (
    <div
      role="status"
      aria-live="polite"
      className="flex min-h-screen items-center justify-center bg-slate-50 px-4 dark:bg-slate-950"
    >
      <span className="sr-only">読み込み中…</span>
      <div className="w-full max-w-sm space-y-3">
        <Skeleton className="h-6 w-1/2" />
        <Skeleton className="h-4 w-full" />
        <Skeleton className="h-4 w-5/6" />
      </div>
    </div>
  );
}

const router = createBrowserRouter([
  {
    element: <RedirectIfAuthenticated />,
    children: [
      { path: "/", element: <LandingPage /> },
      { path: "/login", element: <LoginPage /> },
      { path: "/forgot-password", element: <ForgotPasswordPage /> },
      { path: "/signup", element: <SignupPage /> },
    ],
  },
  // メール内のリンクは、別セッションで既にログイン中でも完了できるべき
  // なので、認証ガードの外に置く（ログイン要求にもリダイレクトにも掛けない）。
  { path: "/reset-password", element: <ResetPasswordPage /> },
  { path: "/signup/confirm", element: <SignupConfirmPage /> },
  // マニュアルはログイン前後どちらからも開けるべきなので、認証ガードの外に置く。
  { path: "/manual", element: <ManualPage /> },
  {
    element: <RequireAuth />,
    children: [
      {
        element: <AppShell />,
        children: [
          { path: "/dashboard", element: <DashboardPage /> },
          { path: "/account/password", element: <PasswordPage /> },
          { path: "/account/mfa", element: <MfaSettingsPage /> },
          { path: "/account/routing", element: <RoutingKeyPage /> },
          { path: "/admin/users", element: <UsersPage /> },
          // 一時的に非表示（上の import コメント参照）。
          // { path: "/admin/gis-layers", element: <GisLayerImportsPage /> },
          { path: "/jobs", element: <JobsPage /> },
          // 新規追加は 1 本の流れにまとめる（S-02 → S-03 → S-12）
          { path: "/new", element: <NewGtfsWizard /> },
          { path: "/projects/:pid", element: <ProjectDetailPage /> },
          { path: "/projects/:pid/audit-log", element: <AuditLogPage /> },
          {
            // Dataset 配下は共通のサイドバー（テーブル一覧）を持つ
            path: "/datasets/:ds",
            element: <DatasetLayout />,
            children: [
              { index: true, element: <DatasetDetailPage /> },
              { path: "tables/:table", element: <TableViewerPage /> },
              {
                path: "map",
                element: (
                  <Suspense
                    fallback={
                      <div className="p-4">
                        <BlockSkeleton lines={3} label="地図を読み込み中…" />
                      </div>
                    }
                  >
                    <MapPage />
                  </Suspense>
                ),
              },
              { path: "create", element: <CreationChecklistPage /> },
              { path: "import", element: <ImportPage /> },
              { path: "export", element: <ExportPage /> },
              // 1 行しかない表は設定画面にする（表で見せると 2 行目を作れてしまう）
              { path: "feed-info", element: <FeedInfoPage /> },
              { path: "readings", element: <ReadingsPage /> },
              { path: "stop-timetable", element: <StopTimetablePage /> },
              { path: "my-timetable", element: <MyTimetablePage /> },
              { path: "diff", element: <DatasetDiffPage /> },
              { path: "fares", element: <FaresPage /> },
              { path: "fares/zones", element: <FareZonesPage /> },
              { path: "fares/distance", element: <FareDistancePage /> },
              { path: "trips/:pk", element: <TripEditorPage /> },
              {
                path: "shapes/:pk",
                element: (
                  <Suspense
                    fallback={
                      <div className="p-4">
                        <BlockSkeleton lines={3} label="地図を読み込み中…" />
                      </div>
                    }
                  >
                    <ShapeEditorPage />
                  </Suspense>
                ),
              },
              { path: "services/:pk", element: <CalendarEditorPage /> },
              { path: "validation", element: <ValidationPage /> },
            ],
          },
        ],
      },
    ],
  },
  { path: "*", element: <NotFoundPage /> },
]);

export function AppRouter() {
  const queryClient = useQueryClient();

  useEffect(() => {
    // 401 を受けたらログイン画面へ。router の外（api/client.ts）から
    // 遷移させるための橋渡し。
    setUnauthorizedHandler(() => {
      // セッション切れの後に前の利用者のキャッシュを残さない
      queryClient.clear();
      if (window.location.pathname !== "/login") {
        const from = `${window.location.pathname}${window.location.search}${window.location.hash}`;
        window.history.replaceState({ from }, "", "/login");
        // React Router に再評価させる
        window.dispatchEvent(new PopStateEvent("popstate"));
      }
    });
    return () => setUnauthorizedHandler(null);
  }, [queryClient]);

  return <RouterProvider router={router} />;
}
