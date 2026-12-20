import { App } from "./App";
import { JudgePreviewPage } from "../pages/JudgePreviewPage";
import { JudgeWorkspacePage } from "../pages/JudgeWorkspacePage";

export function RouteRoot() {
  const path = window.location.pathname.replace(/\/+$/, "") || "/";
  if (path === "/judge") {
    return <JudgePreviewPage />;
  }
  if (path === "/judge/workspace") {
    return <JudgeWorkspacePage />;
  }
  return <App />;
}
