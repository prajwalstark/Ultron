import { Component, lazy, type ReactNode, Suspense, useEffect } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router";
import { whenSignedOut } from "./api/client";
import { queryClient, useGet } from "./api/queries";
import { connectLive } from "./lib/live";
import { Entry } from "./pages/entry";
import { Shell } from "./shell";
import { Button } from "./ui/button";
import { Failed, Loading, Page } from "./ui/page";

const Overview = lazy(() => import("./pages/overview"));
const Chat = lazy(() => import("./pages/chat"));
const Teammates = lazy(() => import("./pages/teammates"));
const Teammate = lazy(() => import("./pages/teammate"));
const Tasks = lazy(() => import("./pages/tasks"));
const Task = lazy(() => import("./pages/task"));
const Approvals = lazy(() => import("./pages/approvals"));
const Automations = lazy(() => import("./pages/automations"));
const Automation = lazy(() => import("./pages/automation"));
const Integrations = lazy(() => import("./pages/integrations"));
const Integration = lazy(() => import("./pages/integration"));
const CustomTool = lazy(() => import("./pages/custom-tool"));
const Mcp = lazy(() => import("./pages/mcp"));
const McpServer = lazy(() => import("./pages/mcp-server"));
const Activity = lazy(() => import("./pages/activity"));
const Settings = lazy(() => import("./pages/settings"));

export function App() {
  const state = useGet("GET /auth/state");
  useEffect(
    () =>
      whenSignedOut(() => void queryClient.invalidateQueries({ queryKey: ["GET /auth/state"] })),
    [],
  );
  if (!state.data)
    return state.error ? (
      <main className="mx-auto max-w-lg p-6">
        <Failed error={state.error} retry={state.refetch} />
      </main>
    ) : null;
  return state.data.user ? <SignedIn key={state.data.user.id} /> : <Entry state={state.data} />;
}

function SignedIn() {
  useEffect(() => connectLive(), []);
  return (
    <Shell>
      <Guard>
        <Suspense
          fallback={
            <div className="mx-auto max-w-6xl px-4 pt-24 md:px-8">
              <Loading />
            </div>
          }
        >
          <Routes>
            <Route index element={<Overview />} />
            <Route path="chat" element={<Chat />} />
            <Route path="chat/:id" element={<Chat />} />
            <Route path="teammates" element={<Teammates />} />
            <Route path="teammates/new" element={<Teammate />} />
            <Route path="teammates/:id" element={<Teammate />} />
            <Route path="teammates/:id/:tab" element={<Teammate />} />
            <Route path="tasks" element={<Tasks />} />
            <Route path="tasks/:id" element={<Task />} />
            <Route path="approvals" element={<Approvals />} />
            <Route path="automations" element={<Automations />} />
            <Route path="automations/new" element={<Automation />} />
            <Route path="automations/:id" element={<Automation />} />
            <Route path="integrations" element={<Integrations />} />
            <Route path="integrations/tools/:id" element={<CustomTool />} />
            <Route path="integrations/:key" element={<Integration />} />
            <Route path="mcp" element={<Mcp />} />
            <Route path="mcp/:id" element={<McpServer />} />
            <Route path="activity" element={<Activity />} />
            <Route path="settings" element={<Navigate to="/settings/account" replace />} />
            <Route path="settings/:tab" element={<Settings />} />
            <Route path="*" element={<Missing />} />
          </Routes>
        </Suspense>
      </Guard>
    </Shell>
  );
}

function Missing() {
  return (
    <Page
      title="Page not found"
      narrow
      intro="There is nothing at this address. Pick a section from the menu."
    >
      {null}
    </Page>
  );
}

/** Keeps the menu usable when one page fails. Moving to another page clears the error. */
function Guard({ children }: { children: ReactNode }) {
  const { pathname } = useLocation();
  return <Boundary key={pathname.split("/")[1]}>{children}</Boundary>;
}

class Boundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  override state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  override render() {
    if (!this.state.failed) return this.props.children;
    return (
      <Page
        title="This page stopped working"
        narrow
        intro="Your data is safe. Loading the page again usually helps, for example after an update of OpenTeammate."
      >
        <Button look="primary" onClick={() => location.reload()}>
          Load the page again
        </Button>
      </Page>
    );
  }
}
