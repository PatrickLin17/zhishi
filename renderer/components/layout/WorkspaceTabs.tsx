import { pageName, WORKSPACES, workspaceForView, type ViewKey } from "../../pageRegistry";

const SINGLE_PAGE_LABELS: Partial<Record<ViewKey, string>> = {
  overview: "排班工作台",
  dutyRoster: "值班表",
  settings: "设置",
};

export function WorkspaceTabs({ active, onNavigate }: { active: ViewKey; onNavigate: (view: ViewKey) => void }) {
  if (active === "settings") {
    return <div className="topbar-workspace"><span className="topbar-workspace-label">设置</span></div>;
  }
  const workspace = WORKSPACES.find((item) => item.key === workspaceForView(active));
  if (!workspace || workspace.pages.length <= 1) {
    return <div className="topbar-workspace"><span className="topbar-workspace-label">{SINGLE_PAGE_LABELS[active] || workspace?.label || pageName(active)}</span></div>;
  }
  return (
    <div className="topbar-workspace">
      <span className="topbar-workspace-label">{workspace.label}</span>
      <nav className="workspace-tabs" aria-label={`${workspace.label}工作区`}>
        {workspace.pages.map((page, index) => {
          const selected = page === active;
          return (
            <button
              key={page}
              type="button"
              className={`workspace-tab${selected ? " is-active" : ""}${workspace.flow ? " has-step" : ""}`}
              aria-current={selected ? "page" : undefined}
              data-workspace-tab={page}
              onClick={() => onNavigate(page)}
            >
              {workspace.flow && <span className="workspace-step" aria-hidden="true">{index + 1}</span>}
              <span>{pageName(page)}</span>
            </button>
          );
        })}
      </nav>
    </div>
  );
}
