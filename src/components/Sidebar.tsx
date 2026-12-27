import { useEffect, useState } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { getVersion } from "@tauri-apps/api/app";
import { invoke } from "@tauri-apps/api/core";
import { ChevronDown, ChevronRight } from "lucide-react";
import { Separator } from "@/components/ui/separator";
import type { ClipStatusCounts } from "@/types";

interface NavItem {
  to: string;
  icon: string;
  label: string;
  tag?: string;
}

const STUDIO_NAV_ITEMS: readonly NavItem[] = [
  { to: "/studio", icon: "\u25C9", label: "Studio Overview" },
  { to: "/clips", icon: "\u2702", label: "Clips" },
  { to: "/review", icon: "\u25B7", label: "Review" },
  { to: "/processing", icon: "\u25B6", label: "Processing" },
  { to: "/editor", icon: "\u270E", label: "Editor" },
  { to: "/distribution", icon: "\u2709", label: "Posting" },
  { to: "/ai-brain", icon: "\u2727", label: "AI Brain" },
  { to: "/whop", icon: "\u2605", label: "Whop Clips", tag: "$$" },
];

const DIAGNOSTICS_NAV_ITEMS: readonly NavItem[] = [
  { to: "/", icon: "\u25A6", label: "Dashboard" },
  { to: "/library", icon: "\u2637", label: "Library" },
  { to: "/minecraft", icon: "\u25A3", label: "Minecraft" },
  { to: "/league", icon: "\u2694", label: "League" },
  { to: "/runescape", icon: "\u2726", label: "RuneScape" },
  { to: "/poe", icon: "\u25C7", label: "Path of Exile" },
  { to: "/tarkov", icon: "\u2316", label: "Tarkov" },
  { to: "/diagnostics", icon: "\u2699", label: "Diagnostics" },
  { to: "/recommendations", icon: "\u2691", label: "Recommendations" },
  { to: "/sessions", icon: "\u25F7", label: "Sessions" },
];

const SETTINGS_NAV_ITEM: NavItem = {
  to: "/settings",
  icon: "\u2630",
  label: "Settings",
};

function SidebarNavItem({
  item,
  badgeCount,
}: {
  item: NavItem;
  badgeCount?: number;
}) {
  return (
    <NavLink
      to={item.to}
      className={({ isActive }) =>
        `flex items-center gap-3 px-3.5 py-2 text-sm rounded-lg transition-colors shrink-0 ${
          isActive
            ? "bg-primary/15 text-primary border-l-2 border-primary font-medium"
            : "text-sidebar-foreground hover:bg-sidebar-accent border-l-2 border-transparent"
        }`
      }
      end={item.to === "/"}
    >
      <span className="text-base w-5 text-center shrink-0">{item.icon}</span>
      <span className="truncate">{item.label}</span>
      {item.tag && (
        <span
          data-testid="sidebar-whop-badge"
          className="ml-auto inline-flex items-center justify-center rounded-full bg-emerald-500/15 border border-emerald-500/40 px-1.5 py-0.5 text-[10px] font-bold leading-none text-emerald-300"
        >
          {item.tag}
        </span>
      )}
      {typeof badgeCount === "number" && badgeCount > 0 && (
        <span
          data-testid="sidebar-review-badge"
          className="ml-auto inline-flex items-center justify-center rounded-full bg-amber-500/20 border border-amber-500/40 px-1.5 py-0.5 text-[10px] font-semibold leading-none text-amber-300 tabular-nums"
        >
          {badgeCount}
        </span>
      )}
    </NavLink>
  );
}

export function Sidebar() {
  const location = useLocation();
  const [version, setVersion] = useState("...");
  const [studioOpen, setStudioOpen] = useState(true);
  const [diagnosticsOpen, setDiagnosticsOpen] = useState(true);
  const [pendingReviewCount, setPendingReviewCount] = useState<number>(0);

  useEffect(() => {
    getVersion().then((v) => setVersion(`v${v}`)).catch(() => setVersion("v3.5.3"));
  }, []);

  useEffect(() => {
    let cancelled = false;
    invoke<ClipStatusCounts>("get_clip_status_counts")
      .then((counts) => {
        if (!cancelled && counts && typeof counts.pending_review === "number") {
          setPendingReviewCount(counts.pending_review);
        }
      })
      .catch(() => {
        /* graceful fallback when backend command is unavailable */
      });
    return () => {
      cancelled = true;
    };
  }, [location.pathname]);

  return (
    <aside className="w-56 bg-sidebar border-r border-sidebar-border flex flex-col shrink-0 h-screen overflow-hidden">
      <div className="flex items-center gap-2.5 px-5 py-4 shrink-0">
        <span className="text-primary text-xl font-bold">{"\u25C8"}</span>
        <span className="text-sidebar-foreground font-bold text-base tracking-tight">GamePilot</span>
      </div>

      <Separator />

      <nav className="flex-1 flex flex-col min-h-0 overflow-hidden">
        <div className="flex-1 overflow-y-auto px-2.5 py-3 space-y-3">
          {/* Game Studio Accordion */}
          <div data-testid="sidebar-group-studio" className="space-y-1">
            <button
              type="button"
              data-testid="sidebar-group-studio-toggle"
              aria-expanded={studioOpen}
              onClick={() => setStudioOpen((open) => !open)}
              className="w-full flex items-center justify-between px-2.5 py-1.5 rounded-md text-[11px] font-semibold uppercase tracking-wider text-muted-foreground hover:text-sidebar-foreground hover:bg-sidebar-accent/60 transition-colors cursor-pointer"
            >
              <span>Game Studio</span>
              {studioOpen ? (
                <ChevronDown className="h-3.5 w-3.5 shrink-0" />
              ) : (
                <ChevronRight className="h-3.5 w-3.5 shrink-0" />
              )}
            </button>
            {studioOpen && (
              <div className="flex flex-col gap-0.5">
                {STUDIO_NAV_ITEMS.map((item) => (
                  <SidebarNavItem
                    key={item.to}
                    item={item}
                    badgeCount={item.to === "/review" ? pendingReviewCount : undefined}
                  />
                ))}
              </div>
            )}
          </div>

          <Separator className="opacity-50" />

          {/* Game Diagnostics Accordion */}
          <div data-testid="sidebar-group-diagnostics" className="space-y-1">
            <button
              type="button"
              data-testid="sidebar-group-diagnostics-toggle"
              aria-expanded={diagnosticsOpen}
              onClick={() => setDiagnosticsOpen((open) => !open)}
              className="w-full flex items-center justify-between px-2.5 py-1.5 rounded-md text-[11px] font-semibold uppercase tracking-wider text-muted-foreground hover:text-sidebar-foreground hover:bg-sidebar-accent/60 transition-colors cursor-pointer"
            >
              <span>Game Diagnostics</span>
              {diagnosticsOpen ? (
                <ChevronDown className="h-3.5 w-3.5 shrink-0" />
              ) : (
                <ChevronRight className="h-3.5 w-3.5 shrink-0" />
              )}
            </button>
            {diagnosticsOpen && (
              <div className="flex flex-col gap-0.5">
                {DIAGNOSTICS_NAV_ITEMS.map((item) => (
                  <SidebarNavItem key={item.to} item={item} />
                ))}
              </div>
            )}
          </div>
        </div>

        <Separator />

        <div className="px-2.5 py-2 shrink-0">
          <SidebarNavItem item={SETTINGS_NAV_ITEM} />
        </div>
      </nav>

      <Separator />

      <div className="px-5 py-2.5 shrink-0 flex items-center justify-between">
        <span className="text-xs text-muted-foreground">{version}</span>
        <span className="text-[10px] uppercase tracking-wider text-muted-foreground/70">Noir Bento</span>
      </div>
    </aside>
  );
}
