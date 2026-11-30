import { useState, useEffect, useCallback } from "react";
import { invoke, convertFileSrc } from "@tauri-apps/api/core";
import { openUrl } from "@tauri-apps/plugin-opener";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Separator } from "@/components/ui/separator";
import type { Clip } from "@/types";

interface DistEntry {
  id: string;
  clip_id: string;
  platform: string;
  status: string;
  scheduled_at: string | null;
  posted_at: string | null;
  engagement_data: string | null;
  clip_title: string | null;
}

interface PostizIntegration {
  id: string;
  name: string;
  identifier: string;
  picture?: string | null;
  disabled?: boolean;
  profile?: string | null;
}

interface PostizSystemStatus {
  docker_installed: boolean;
  docker_running: boolean;
  local_container_running: boolean;
  compose_dir: string;
  compose_exists: boolean;
  api_reachable: boolean;
  api_base: string;
  integrations: PostizIntegration[];
  error?: string | null;
}

function defaultScheduleInput(): string {
  const d = new Date(Date.now() + 60 * 60 * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function buildDefaultCaption(clip: Clip | null): string {
  if (!clip) return "";
  let summary = "";
  if (clip.rationale) {
    try {
      const r = JSON.parse(clip.rationale);
      if (typeof r?.what_happened === "string") summary = r.what_happened;
    } catch { /* ignore */ }
  }
  const gameTag = clip.game_id ? `#${clip.game_id.replace(/[^a-zA-Z0-9]/g, "")}` : "";
  const base = summary || clip.title || "Gaming highlight";
  return `${base}\n\n#gaming ${gameTag} #clips`.trim();
}

export function DistributionHub() {
  const navigate = useNavigate();
  const [history, setHistory] = useState<DistEntry[]>([]);
  const [clips, setClips] = useState<Clip[]>([]);
  const [showAllClips, setShowAllClips] = useState(false);

  const [postizUrl, setPostizUrl] = useState("http://localhost:4007");
  const [postizKey, setPostizKey] = useState("");
  const [discordWebhook, setDiscordWebhook] = useState("");
  const [status, setStatus] = useState<PostizSystemStatus | null>(null);
  const [checking, setChecking] = useState(false);
  const [dockerBusy, setDockerBusy] = useState(false);
  const [setupOpen, setSetupOpen] = useState(true);

  const [selectedClipId, setSelectedClipId] = useState<string>("");
  const [useAiEdit, setUseAiEdit] = useState<boolean>(true);
  const [postTitle, setPostTitle] = useState<string>("");
  const [caption, setCaption] = useState<string>("");
  const [selectedChannels, setSelectedChannels] = useState<string[]>([]);
  const [publishMode, setPublishMode] = useState<"now" | "schedule" | "draft">("now");
  const [scheduleLocal, setScheduleLocal] = useState<string>(defaultScheduleInput);
  const [publishing, setPublishing] = useState(false);
  const [sharingDiscord, setSharingDiscord] = useState(false);

  const refreshStatus = useCallback(async (urlToCheck: string, keyToCheck: string) => {
    setChecking(true);
    try {
      const res = await invoke<PostizSystemStatus>("check_postiz_status", {
        postizUrl: urlToCheck,
        apiKey: keyToCheck,
      });
      setStatus(res);
      if (res.integrations.length > 0) {
        setSelectedChannels(prev =>
          prev.length > 0
            ? prev.filter(id => res.integrations.some(ch => ch.id === id))
            : res.integrations.filter(ch => !ch.disabled).map(ch => ch.id)
        );
        setSetupOpen(false);
      }
    } catch {
      /* ignore probe errors */
    } finally {
      setChecking(false);
    }
  }, []);

  const loadData = useCallback(async () => {
    try {
      const entries = await invoke<DistEntry[]>("get_distribution_history");
      setHistory(entries);
    } catch {
      setHistory([]);
    }

    let url = "http://localhost:4007";
    let key = "";
    try {
      const cfg = await invoke<Record<string, unknown>>("get_clipper_config");
      if (typeof cfg?.postiz_url === "string" && cfg.postiz_url.trim()) url = cfg.postiz_url;
      if (typeof cfg?.postiz_api_key === "string") key = cfg.postiz_api_key;
      setPostizUrl(url);
      setPostizKey(key);
    } catch { /* ignore */ }

    try {
      const wh = await invoke<string | null>("get_preference", { key: "discord_webhook_url" });
      setDiscordWebhook(wh || "");
    } catch { /* ignore */ }

    try {
      const all = await invoke<Clip[]>("list_clips", { gameId: null, status: null, limit: 100 });
      const playable = all.filter(c => Boolean(c.edited_clip_path || c.clip_path));
      setClips(playable);
      if (playable.length > 0) {
        setSelectedClipId(prev => prev || (playable.find(c => c.status === "approved") ?? playable[0]).id);
      }
    } catch {
      setClips([]);
    }

    await refreshStatus(url, key);
  }, [refreshStatus]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const visibleClips = showAllClips
    ? clips
    : (clips.some(c => c.status === "approved") ? clips.filter(c => c.status === "approved") : clips);

  const selectedClip = clips.find(c => c.id === selectedClipId) ?? visibleClips[0] ?? null;

  useEffect(() => {
    if (!selectedClip) return;
    setPostTitle(selectedClip.title ?? "Gaming Highlight");
    setCaption(buildDefaultCaption(selectedClip));
    setUseAiEdit(Boolean(selectedClip.edited_clip_path));
  }, [selectedClip?.id]);

  const saveAndConnect = async (overrideUrl?: string, overrideKey?: string) => {
    const u = (overrideUrl ?? postizUrl).trim() || "http://localhost:4007";
    const k = (overrideKey ?? postizKey).trim();
    setPostizUrl(u);
    setPostizKey(k);
    try {
      await invoke("set_clipper_config", { key: "postiz_url", value: u });
      await invoke("set_clipper_config", { key: "postiz_api_key", value: k });
      await refreshStatus(u, k);
      toast.success("Postiz connection updated");
    } catch (e) {
      toast.error(`Failed to save Postiz config: ${e}`);
    }
  };

  const handleGenerateCompose = async () => {
    setDockerBusy(true);
    try {
      const res = await invoke<{ dir: string; compose_path: string; url: string }>("generate_postiz_compose");
      toast.success(`Generated self-hosted Postiz stack at ${res.compose_path}`);
      await refreshStatus(postizUrl, postizKey);
    } catch (e) {
      toast.error(`Compose generation failed: ${e}`);
    } finally {
      setDockerBusy(false);
    }
  };

  const handleStartDocker = async () => {
    setDockerBusy(true);
    toast.info("Starting local Postiz containers via Docker Compose (first run pulls images)...");
    try {
      await invoke("start_local_postiz");
      await invoke("set_clipper_config", { key: "postiz_url", value: "http://localhost:4007" });
      setPostizUrl("http://localhost:4007");
      toast.success("Local Postiz started on http://localhost:4007");
      await refreshStatus("http://localhost:4007", postizKey);
    } catch (e) {
      toast.error(String(e));
    } finally {
      setDockerBusy(false);
    }
  };

  const handleStopDocker = async () => {
    setDockerBusy(true);
    try {
      await invoke("stop_local_postiz");
      toast.success("Local Postiz containers stopped (RAM freed)");
      await refreshStatus(postizUrl, postizKey);
    } catch (e) {
      toast.error(`Stop failed: ${e}`);
    } finally {
      setDockerBusy(false);
    }
  };

  const toggleChannel = (id: string) => {
    setSelectedChannels(prev =>
      prev.includes(id) ? prev.filter(x => x !== id) : [...prev, id]
    );
  };

  const handlePublish = async () => {
    if (!selectedClip) return;
    if (!status?.api_reachable || selectedChannels.length === 0) {
      toast.error("Connect Postiz and select at least one channel first.");
      return;
    }
    const targets = status.integrations
      .filter(ch => selectedChannels.includes(ch.id))
      .map(ch => ({ integration_id: ch.id, identifier: ch.identifier }));

    let isoSchedule: string | null = null;
    if (publishMode === "schedule") {
      const parsed = new Date(scheduleLocal);
      if (Number.isNaN(parsed.getTime())) {
        toast.error("Pick a valid schedule date and time.");
        return;
      }
      isoSchedule = parsed.toISOString();
    }

    setPublishing(true);
    toast.info(`Uploading MP4 and ${publishMode === "now" ? "publishing" : publishMode === "schedule" ? "scheduling" : "saving draft"} to ${targets.length} channel${targets.length !== 1 ? "s" : ""}...`);
    try {
      const res = await invoke<{ channels_count: number; status: string }>("publish_clip_to_postiz", {
        clipId: selectedClip.id,
        useAiEdit,
        postizUrl: postizUrl.trim(),
        apiKey: postizKey.trim(),
        targets,
        title: postTitle.trim() || selectedClip.title || "Gaming Highlight",
        content: caption.trim() || postTitle.trim() || "Gaming highlight",
        postType: publishMode,
        scheduleDate: isoSchedule,
      });
      toast.success(
        res.status === "posted"
          ? `Published MP4 clip to ${res.channels_count} channel${res.channels_count !== 1 ? "s" : ""}!`
          : res.status === "scheduled"
            ? `Scheduled MP4 clip for ${res.channels_count} channel${res.channels_count !== 1 ? "s" : ""}!`
            : `Saved draft in Postiz for ${res.channels_count} channel${res.channels_count !== 1 ? "s" : ""}!`
      );
      await loadData();
    } catch (e) {
      toast.error(`Publish failed: ${e}`);
    } finally {
      setPublishing(false);
    }
  };

  const handleDiscordShare = async () => {
    if (!selectedClip) return;
    if (!discordWebhook.trim()) {
      toast.error("Set a Discord Webhook URL in Settings first.");
      navigate("/settings");
      return;
    }
    setSharingDiscord(true);
    toast.info("Uploading clip to Discord Webhook...");
    try {
      const res = await invoke<{ attached_video?: boolean }>("share_clip_to_discord", {
        clipId: selectedClip.id,
        useAiEdit,
        webhookUrl: discordWebhook.trim(),
        caption: caption.trim(),
      });
      toast.success(res.attached_video ? "Clip video uploaded to Discord!" : "Clip message posted to Discord!");
      await loadData();
    } catch (e) {
      toast.error(`Discord share failed: ${e}`);
    } finally {
      setSharingDiscord(false);
    }
  };

  const scheduled = history.filter(h => h.status === "scheduled");
  const posted = history.filter(h => h.status === "posted");
  const drafts = history.filter(h => h.status === "draft");

  const totalViews = posted.reduce((sum, p) => {
    try { const d = JSON.parse(p.engagement_data || "{}"); return sum + (d.views || 0); } catch { return sum; }
  }, 0);
  const totalLikes = posted.reduce((sum, p) => {
    try { const d = JSON.parse(p.engagement_data || "{}"); return sum + (d.likes || 0); } catch { return sum; }
  }, 0);

  const previewVideoPath = selectedClip
    ? (useAiEdit && selectedClip.edited_clip_path ? selectedClip.edited_clip_path : (selectedClip.clip_path || selectedClip.edited_clip_path || ""))
    : "";

  const integrations = status?.integrations ?? [];
  const connected = Boolean(status?.api_reachable);

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-2xl font-bold tracking-tight">Posting</h2>
            <Badge variant={connected ? "default" : "secondary"}>
              {connected
                ? `Connected (${integrations.length} channel${integrations.length !== 1 ? "s" : ""})`
                : status?.local_container_running
                  ? "Local Postiz Running"
                  : "Setup Required"}
            </Badge>
          </div>
          <p className="text-muted-foreground text-sm mt-0.5">
            Upload rendered MP4 clips to TikTok, YouTube Shorts, Instagram, X, and more via free self-hosted Postiz (Docker) or Discord Webhooks.
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" size="sm" onClick={() => setSetupOpen(o => !o)}>
            {setupOpen ? "Hide Self-Host Setup" : "Self-Host & Connection"}
          </Button>
          <Button variant="outline" size="sm" disabled={checking} onClick={() => refreshStatus(postizUrl, postizKey)}>
            {checking ? "Checking..." : "Refresh Channels"}
          </Button>
        </div>
      </div>

      {/* Summary metrics */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
        <Card><CardContent className="pt-4"><div className="text-2xl font-bold">{integrations.length}</div><div className="text-xs text-muted-foreground">Connected Channels</div></CardContent></Card>
        <Card><CardContent className="pt-4"><div className="text-2xl font-bold text-blue-400">{scheduled.length}</div><div className="text-xs text-muted-foreground">Scheduled</div></CardContent></Card>
        <Card><CardContent className="pt-4"><div className="text-2xl font-bold text-green-400">{posted.length}</div><div className="text-xs text-muted-foreground">Published</div></CardContent></Card>
        <Card><CardContent className="pt-4"><div className="text-2xl font-bold">{(totalViews + totalLikes).toLocaleString()}</div><div className="text-xs text-muted-foreground">Tracked Views + Likes</div></CardContent></Card>
      </div>

      {/* Self-Hosted Postiz ($0/mo) & API Connection Panel */}
      {setupOpen && (
        <Card>
          <CardHeader className="pb-3">
            <div className="flex items-center justify-between flex-wrap gap-2">
              <CardTitle className="text-base">Postiz Connection &amp; Free Self-Hosting (Docker)</CardTitle>
              <div className="flex items-center gap-1.5 text-xs">
                <Badge variant={status?.docker_running ? "default" : "outline"}>
                  Docker: {status?.docker_running ? "Running" : status?.docker_installed ? "Stopped" : "Not Installed"}
                </Badge>
                {status?.local_container_running && (
                  <Badge variant="default">Container Up (:4007)</Badge>
                )}
              </div>
            </div>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="rounded-lg bg-muted/50 border border-border p-3 space-y-2.5">
              <div className="flex items-center justify-between flex-wrap gap-2">
                <div>
                  <p className="text-sm font-medium">1. Run Postiz Free Locally ($0/month, Open Source)</p>
                  <p className="text-xs text-muted-foreground">
                    Generates a complete Docker Compose stack (Postiz + Postgres + Redis + Temporal) on <code className="font-mono">http://localhost:4007</code> so you never pay a subscription.
                  </p>
                </div>
                <div className="flex gap-1.5 flex-wrap">
                  <Button variant="outline" size="sm" className="text-xs" disabled={dockerBusy} onClick={handleGenerateCompose}>
                    {status?.compose_exists ? "Regenerate Compose" : "Generate Self-Hosted Config"}
                  </Button>
                  {status?.compose_exists && status.compose_dir && (
                    <Button variant="ghost" size="sm" className="text-xs" onClick={() => invoke("shell_open", { path: status.compose_dir }).catch(() => {})}>
                      Open Folder
                    </Button>
                  )}
                  {!status?.local_container_running ? (
                    <Button size="sm" className="text-xs" disabled={dockerBusy} onClick={handleStartDocker}>
                      {dockerBusy ? "Starting..." : "Start Local Postiz"}
                    </Button>
                  ) : (
                    <>
                      <Button size="sm" variant="secondary" className="text-xs" onClick={() => openUrl("http://localhost:4007").catch(() => {})}>
                        Open Postiz UI
                      </Button>
                      <Button size="sm" variant="destructive" className="text-xs" disabled={dockerBusy} onClick={handleStopDocker}>
                        Stop Local Postiz
                      </Button>
                    </>
                  )}
                </div>
              </div>
              {status?.compose_exists && (
                <p className="text-[11px] font-mono text-muted-foreground truncate">
                  Compose file ready: {status.compose_dir}\docker-compose.yml
                </p>
              )}
            </div>

            <Separator />

            <div className="space-y-2">
              <p className="text-sm font-medium">2. Connect GamePilot to Your Postiz Instance</p>
              <p className="text-xs text-muted-foreground">
                In Postiz, link your TikTok / YouTube / Instagram / X accounts, then copy your API Key from <strong>Postiz Settings &rarr; Developers</strong>.
              </p>
              <div className="grid grid-cols-1 md:grid-cols-[1fr_1fr_auto] gap-2">
                <input
                  type="text"
                  aria-label="Posting Postiz URL"
                  className="text-sm bg-muted border border-border rounded px-3 py-1.5"
                  placeholder="http://localhost:4007 or https://api.postiz.com"
                  value={postizUrl}
                  onChange={e => setPostizUrl(e.target.value)}
                />
                <input
                  type="password"
                  aria-label="Posting Postiz API Key"
                  className="text-sm bg-muted border border-border rounded px-3 py-1.5"
                  placeholder="Postiz API key"
                  value={postizKey}
                  onChange={e => setPostizKey(e.target.value)}
                />
                <Button size="sm" disabled={checking} onClick={() => saveAndConnect()}>
                  {checking ? "Connecting..." : "Test & Load Channels"}
                </Button>
              </div>
              <div className="flex items-center gap-2 text-xs">
                <Button variant="ghost" size="sm" className="h-6 px-2 text-xs" onClick={() => setPostizUrl("http://localhost:4007")}>
                  Use Local (localhost:4007)
                </Button>
                <Button variant="ghost" size="sm" className="h-6 px-2 text-xs" onClick={() => setPostizUrl("https://api.postiz.com")}>
                  Use Postiz Cloud
                </Button>
                {status?.api_base && (
                  <span className="text-muted-foreground ml-auto font-mono text-[11px]">
                    API: {status.api_base}
                  </span>
                )}
              </div>
              {status?.error && (
                <p className="text-xs text-destructive">{status.error}</p>
              )}
            </div>
          </CardContent>
        </Card>
      )}

      {/* Multi-Platform Clip Composer */}
      <Card>
        <CardHeader className="pb-3">
          <div className="flex items-center justify-between flex-wrap gap-2">
            <CardTitle className="text-base">Clip Composer &amp; Multi-Platform Uploader</CardTitle>
            <div className="flex items-center gap-2">
              <Button
                variant={showAllClips ? "default" : "outline"}
                size="sm"
                className="text-xs h-7"
                onClick={() => setShowAllClips(s => !s)}
              >
                {showAllClips ? `Showing All (${clips.length})` : `Approved Clips (${visibleClips.length})`}
              </Button>
            </div>
          </div>
        </CardHeader>
        <CardContent>
          {visibleClips.length === 0 ? (
            <div className="py-10 text-center space-y-2">
              <p className="text-sm text-muted-foreground">No rendered clips available yet. Process a video or approve clips in Review first.</p>
              <Button variant="outline" size="sm" onClick={() => navigate("/review")}>Go to Review</Button>
            </div>
          ) : (
            <div className="grid grid-cols-1 lg:grid-cols-[1fr_1.1fr] gap-5">
              {/* Left: Clip Selector & Inline Preview */}
              <div className="space-y-3">
                <div>
                  <label className="text-xs font-medium text-muted-foreground block mb-1">Clip to Publish</label>
                  <select
                    aria-label="Select Clip to Publish"
                    className="w-full text-sm bg-muted border border-border rounded px-2.5 py-1.5"
                    value={selectedClip?.id ?? ""}
                    onChange={e => setSelectedClipId(e.target.value)}
                  >
                    {visibleClips.map(c => (
                      <option key={c.id} value={c.id}>
                        [{c.game_id ?? "game"}] {c.title ?? "Untitled"} ({c.duration_ms ? `${Math.round(c.duration_ms / 1000)}s` : "?"} · {c.status})
                      </option>
                    ))}
                  </select>
                </div>

                {selectedClip && (
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex gap-1">
                      <Button
                        variant={!useAiEdit ? "default" : "outline"}
                        size="sm"
                        className="text-xs h-7"
                        onClick={() => setUseAiEdit(false)}
                      >
                        Original MP4
                      </Button>
                      <Button
                        variant={useAiEdit ? "default" : "outline"}
                        size="sm"
                        className="text-xs h-7"
                        disabled={!selectedClip.edited_clip_path}
                        onClick={() => setUseAiEdit(true)}
                      >
                        AI Edit MP4
                      </Button>
                    </div>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="text-xs h-7"
                      onClick={() => navigate(`/editor?clipId=${selectedClip.id}`)}
                    >
                      Open in Editor
                    </Button>
                  </div>
                )}

                {previewVideoPath ? (
                  <div className="rounded-lg overflow-hidden bg-black aspect-video flex items-center justify-center">
                    <video
                      key={previewVideoPath}
                      src={convertFileSrc(previewVideoPath)}
                      controls
                      preload="metadata"
                      className="w-full h-full object-contain"
                    />
                  </div>
                ) : (
                  <div className="rounded-lg bg-muted aspect-video flex items-center justify-center text-xs text-muted-foreground">
                    No MP4 file rendered for this clip yet
                  </div>
                )}
              </div>

              {/* Right: Metadata, Channels, Schedule & Publish */}
              <div className="space-y-3">
                <div>
                  <label className="text-xs font-medium text-muted-foreground block mb-1">Post Title (YouTube / Video Title)</label>
                  <input
                    type="text"
                    aria-label="Post Title"
                    className="w-full text-sm bg-muted border border-border rounded px-3 py-1.5"
                    value={postTitle}
                    onChange={e => setPostTitle(e.target.value)}
                  />
                </div>

                <div>
                  <label className="text-xs font-medium text-muted-foreground block mb-1">Caption &amp; Hashtags</label>
                  <textarea
                    aria-label="Post Caption"
                    className="w-full text-sm bg-muted border border-border rounded p-2.5 h-24 resize-y"
                    value={caption}
                    onChange={e => setCaption(e.target.value)}
                  />
                </div>

                <div>
                  <label className="text-xs font-medium text-muted-foreground block mb-1.5">Target Postiz Channels</label>
                  {integrations.length === 0 ? (
                    <p className="text-xs text-muted-foreground bg-muted/50 rounded p-2.5">
                      No Postiz channels loaded yet. Start Local Postiz or enter your Postiz URL + API key above and click <strong>Test &amp; Load Channels</strong>.
                    </p>
                  ) : (
                    <div className="flex flex-wrap gap-1.5">
                      {integrations.map(ch => {
                        const active = selectedChannels.includes(ch.id);
                        return (
                          <Button
                            key={ch.id}
                            variant={active ? "default" : "outline"}
                            size="sm"
                            className="text-xs h-7 gap-1.5"
                            disabled={ch.disabled}
                            onClick={() => toggleChannel(ch.id)}
                          >
                            <span className="capitalize font-semibold">{ch.identifier}</span>
                            <span className="opacity-80">{ch.name}</span>
                          </Button>
                        );
                      })}
                    </div>
                  )}
                </div>

                <div className="flex items-center gap-2 flex-wrap pt-1">
                  <span className="text-xs font-medium text-muted-foreground">Mode:</span>
                  {(["now", "schedule", "draft"] as const).map(m => (
                    <Button
                      key={m}
                      variant={publishMode === m ? "default" : "outline"}
                      size="sm"
                      className="text-xs h-7 capitalize"
                      onClick={() => setPublishMode(m)}
                    >
                      {m === "now" ? "Post Now" : m === "schedule" ? "Schedule" : "Save Draft"}
                    </Button>
                  ))}
                  {publishMode === "schedule" && (
                    <input
                      type="datetime-local"
                      aria-label="Schedule Date Time"
                      className="text-xs bg-muted border border-border rounded px-2 py-1 ml-auto"
                      value={scheduleLocal}
                      onChange={e => setScheduleLocal(e.target.value)}
                    />
                  )}
                </div>

                <Separator />

                <div className="flex gap-2 flex-wrap">
                  <Button
                    className="flex-1"
                    disabled={publishing || !connected || selectedChannels.length === 0 || !selectedClip}
                    onClick={handlePublish}
                  >
                    {publishing
                      ? "Uploading MP4 & Publishing..."
                      : publishMode === "now"
                        ? `Upload & Publish (${selectedChannels.length})`
                        : publishMode === "schedule"
                          ? `Upload & Schedule (${selectedChannels.length})`
                          : `Upload & Save Draft (${selectedChannels.length})`}
                  </Button>
                  <Button
                    variant="outline"
                    disabled={sharingDiscord || !selectedClip}
                    onClick={handleDiscordShare}
                  >
                    {sharingDiscord ? "Sending..." : "Share to Discord"}
                  </Button>
                </div>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Scheduled Queue */}
      {scheduled.length > 0 && (
        <div className="space-y-2.5">
          <h3 className="text-sm font-semibold text-muted-foreground">Scheduled ({scheduled.length})</h3>
          {scheduled.map(entry => (
            <Card key={entry.id}>
              <CardContent className="py-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <Badge variant="outline" className="capitalize">{entry.platform}</Badge>
                    <span className="text-sm truncate">{entry.clip_title ?? entry.clip_id}</span>
                  </div>
                  <span className="text-xs text-muted-foreground shrink-0">{entry.scheduled_at ?? "Pending"}</span>
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      {/* Drafts */}
      {drafts.length > 0 && (
        <div className="space-y-2.5">
          <h3 className="text-sm font-semibold text-muted-foreground">Saved Drafts ({drafts.length})</h3>
          {drafts.map(entry => (
            <Card key={entry.id} className="bg-muted/30">
              <CardContent className="py-2.5 flex items-center justify-between text-xs">
                <div className="flex items-center gap-2">
                  <Badge variant="secondary" className="capitalize">{entry.platform}</Badge>
                  <span>{entry.clip_title ?? entry.clip_id}</span>
                </div>
                <span className="text-muted-foreground">Draft in Postiz</span>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      {/* Post History */}
      {posted.length > 0 && (
        <div className="space-y-2.5">
          <h3 className="text-sm font-semibold text-muted-foreground">Post History ({posted.length})</h3>
          <div className="rounded-lg border overflow-hidden">
            <table className="w-full text-sm">
              <thead className="bg-muted/50">
                <tr>
                  <th className="text-left px-3 py-2 text-xs font-medium">Clip</th>
                  <th className="text-left px-3 py-2 text-xs font-medium">Platform</th>
                  <th className="text-left px-3 py-2 text-xs font-medium">Posted</th>
                  <th className="text-right px-3 py-2 text-xs font-medium">Views</th>
                  <th className="text-right px-3 py-2 text-xs font-medium">Likes</th>
                </tr>
              </thead>
              <tbody>
                {posted.map(entry => {
                  let views = 0, likes = 0;
                  try { const d = JSON.parse(entry.engagement_data || "{}"); views = d.views || 0; likes = d.likes || 0; } catch {}
                  return (
                    <tr key={entry.id} className="border-t border-border/50">
                      <td className="px-3 py-2 text-xs">{entry.clip_title ?? entry.clip_id}</td>
                      <td className="px-3 py-2 text-xs"><Badge variant="outline" className="text-xs capitalize">{entry.platform}</Badge></td>
                      <td className="px-3 py-2 text-xs text-muted-foreground">{entry.posted_at ?? "-"}</td>
                      <td className="px-3 py-2 text-xs text-right">{views.toLocaleString()}</td>
                      <td className="px-3 py-2 text-xs text-right">{likes.toLocaleString()}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
