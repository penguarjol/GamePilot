import { useState, useEffect, useCallback } from "react";
import { invoke, convertFileSrc } from "@tauri-apps/api/core";
import { openUrl } from "@tauri-apps/plugin-opener";
import { useNavigate } from "react-router-dom";
import { CalendarClock, Check, Trash2, X } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Separator } from "@/components/ui/separator";
import { Switch } from "@/components/ui/switch";
import {
  clearDistributionQueue,
  deleteDistributionEntry,
  updateDistributionEntry,
} from "@/lib/tauri";
import type { Clip } from "@/types";

interface ViralBenchmarks {
  game_id: string;
  source: string;
  median_duration_s: number;
  top_hooks: string[];
  hashtags: string[];
  trending_topics: string[];
  sample_count: number;
  fetched_at: string;
}

interface ExportPackResult {
  pack_dir?: string;
  folder_path?: string;
  files?: string[];
  landscape_path?: string;
  vertical_path?: string;
  thumbnail_path?: string;
  caption?: string;
  caption_text?: string;
  hashtags?: string[];
}

interface BatchScheduleResult {
  mode?: string;
  processed?: number;
  scheduled?: number;
  failed?: number;
  items?: unknown[];
  results?: unknown[];
  batch_dir?: string;
  message?: string;
}

interface ViralThumbnailVariant {
  style: string;
  label: string;
  path: string;
  peak_ms: number;
}

interface ViralThumbnailsResult {
  hook_text: string;
  variants: ViralThumbnailVariant[];
}

function formatViralSourceLabel(source: string): string {
  const s = source.toLowerCase();
  if (s.includes("scrapebadger") || s.includes("tiktok")) return "ScrapeBadger TikTok";
  if (s.includes("reddit")) return "Reddit Pulse";
  return "Game Playbook";
}

function normalizeHashtag(tag: string): string {
  const cleaned = tag.trim().replace(/^#+/, "").replace(/\s+/g, "");
  return cleaned ? `#${cleaned}` : "";
}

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

function toDatetimeLocalInput(raw: string | null): string {
  if (!raw) return defaultScheduleInput();
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.getTime())) return defaultScheduleInput();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${parsed.getFullYear()}-${pad(parsed.getMonth() + 1)}-${pad(parsed.getDate())}T${pad(parsed.getHours())}:${pad(parsed.getMinutes())}`;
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
  const [discordAutoFit, setDiscordAutoFit] = useState(true);

  const [viralBenchmarks, setViralBenchmarks] = useState<ViralBenchmarks | null>(null);
  const [loadingViral, setLoadingViral] = useState(false);

  const [batchCadenceHours, setBatchCadenceHours] = useState<number>(24);
  const [batchApplyHooks, setBatchApplyHooks] = useState<boolean>(true);
  const [batchScheduling, setBatchScheduling] = useState<boolean>(false);

  const [packLayout, setPackLayout] = useState<"center" | "blur_canvas" | "split_focus">("blur_canvas");
  const [exportingPack, setExportingPack] = useState(false);
  const [lastExportPack, setLastExportPack] = useState<ExportPackResult | null>(null);

  const [generatingThumbnails, setGeneratingThumbnails] = useState(false);
  const [thumbnailVariants, setThumbnailVariants] = useState<ViralThumbnailVariant[]>([]);
  const [activeThumbnailPath, setActiveThumbnailPath] = useState<string | null>(null);

  const [reschedulingId, setReschedulingId] = useState<string | null>(null);
  const [rescheduleValue, setRescheduleValue] = useState<string>(defaultScheduleInput);
  const [savingReschedule, setSavingReschedule] = useState(false);
  const [confirmClearScope, setConfirmClearScope] = useState<"scheduled" | "failed" | null>(null);
  const [clearingScope, setClearingScope] = useState(false);
  const [excludedBatchIds, setExcludedBatchIds] = useState<Set<string>>(() => new Set());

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
    setLastExportPack(null);
    setThumbnailVariants([]);
    setActiveThumbnailPath(selectedClip.thumbnail_path ?? null);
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
    toast.info(discordAutoFit ? "Compressing (< 9.5 MB) & uploading clip to Discord..." : "Uploading clip to Discord Webhook...");
    try {
      const res = await invoke<{ attached_video?: boolean }>("share_clip_to_discord", {
        clipId: selectedClip.id,
        useAiEdit,
        webhookUrl: discordWebhook.trim(),
        caption: caption.trim(),
        autoFitDiscord: discordAutoFit,
      });
      toast.success(res.attached_video ? "Clip video uploaded to Discord!" : "Clip message posted to Discord!");
      await loadData();
    } catch (e) {
      toast.error(`Discord share failed: ${e}`);
    } finally {
      setSharingDiscord(false);
    }
  };

  const handleApplyViralHooks = async (forceRefresh = false) => {
    const gameId = selectedClip?.game_id || "gaming";
    setLoadingViral(true);
    try {
      const res = await invoke<ViralBenchmarks>("sync_game_viral_benchmarks", {
        gameId,
        force: forceRefresh,
      });
      setViralBenchmarks(res);

      const topHook = res.top_hooks?.[0]?.trim() || "";
      const freshTags = (res.hashtags || []).map(normalizeHashtag).filter(Boolean);
      setCaption(prev => {
        const trimmed = prev.trim();
        const existingLower = trimmed.toLowerCase();
        const missingTags = freshTags.filter(t => !existingLower.includes(t.toLowerCase()));
        let next = trimmed;
        if (topHook && !existingLower.includes(topHook.toLowerCase())) {
          next = next ? `${topHook}\n${next}` : topHook;
        }
        if (missingTags.length > 0) {
          next = next ? `${next}\n${missingTags.join(" ")}` : missingTags.join(" ");
        }
        return next;
      });
      toast.success(`Applied viral hooks & hashtags (${formatViralSourceLabel(res.source)})`);
    } catch (e) {
      toast.error(`Viral hooks sync failed: ${e}`);
    } finally {
      setLoadingViral(false);
    }
  };

  const applyHookIdea = (hook: string) => {
    const clean = hook.trim();
    if (!clean) return;
    setCaption(prev => {
      const lines = prev.trim().split("\n");
      if (lines[0]?.toLowerCase() === clean.toLowerCase()) return prev;
      return prev.trim() ? `${clean}\n${prev.trim()}` : clean;
    });
    toast.success("Inserted hook into caption");
  };

  const approvedClips = clips.filter(c => c.status === "approved");
  const batchClips = approvedClips.filter(c => !excludedBatchIds.has(c.id));
  const approvedClipsCount = batchClips.length;

  const handleExcludeFromBatch = (clipId: string) => {
    setExcludedBatchIds(prev => {
      const next = new Set(prev);
      next.add(clipId);
      return next;
    });
  };

  const handleRestoreBatchClips = () => {
    setExcludedBatchIds(new Set());
  };

  const handleBatchScheduleApproved = async () => {
    if (!status?.api_reachable || selectedChannels.length === 0) {
      toast.error("Connect Postiz and select at least one channel first.");
      return;
    }
    if (batchClips.length === 0) {
      toast.info("No clips remaining in the Ready-to-Post batch list.");
      return;
    }
    const targets = status.integrations
      .filter(ch => selectedChannels.includes(ch.id))
      .map(ch => ({ integration_id: ch.id, identifier: ch.identifier }));
    setBatchScheduling(true);
    toast.info(`Batch-scheduling ${batchClips.length} approved clip${batchClips.length !== 1 ? "s" : ""} every ${batchCadenceHours}h...`);
    try {
      const res = await invoke<BatchScheduleResult>("batch_schedule_approved", {
        mode: "postiz",
        platform: targets[0]?.identifier ?? "tiktok",
        cadenceHours: batchCadenceHours,
        postizUrl: postizUrl.trim(),
        apiKey: postizKey.trim(),
        targets,
        clipIds: batchClips.map(c => c.id),
      });
      const count = res.processed ?? res.scheduled ?? 0;
      const failed = res.failed ?? 0;
      if (count > 0) {
        toast.success(`Scheduled ${count} approved clip${count !== 1 ? "s" : ""}${failed > 0 ? ` (${failed} failed)` : ""}`);
      } else {
        toast.info(res.message || (failed > 0 ? `Batch scheduling failed for ${failed} clip(s)` : "No unscheduled approved clips found"));
      }
      await loadData();
    } catch (e) {
      toast.error(`Batch schedule failed: ${e}`);
    } finally {
      setBatchScheduling(false);
    }
  };

  const handleRemoveEntry = async (entryId: string) => {
    try {
      await deleteDistributionEntry(entryId);
      setHistory(prev => prev.filter(e => e.id !== entryId));
      if (reschedulingId === entryId) setReschedulingId(null);
      toast.success("Distribution entry removed");
    } catch (e) {
      toast.error(`Failed to remove entry: ${e}`);
    }
  };

  const handleStartReschedule = (entry: DistEntry) => {
    setReschedulingId(entry.id);
    setRescheduleValue(toDatetimeLocalInput(entry.scheduled_at));
  };

  const handleSaveReschedule = async (entryId: string) => {
    const parsed = new Date(rescheduleValue);
    if (Number.isNaN(parsed.getTime())) {
      toast.error("Pick a valid reschedule date and time.");
      return;
    }
    setSavingReschedule(true);
    try {
      const iso = parsed.toISOString();
      await updateDistributionEntry(entryId, { scheduledAt: iso, status: "scheduled" });
      setReschedulingId(null);
      toast.success("Post rescheduled");
      await loadData();
    } catch (e) {
      toast.error(`Reschedule failed: ${e}`);
    } finally {
      setSavingReschedule(false);
    }
  };

  const handleClearQueue = async (scope: "scheduled" | "failed") => {
    if (confirmClearScope !== scope) {
      setConfirmClearScope(scope);
      return;
    }
    setClearingScope(true);
    try {
      const count = await clearDistributionQueue(scope);
      setConfirmClearScope(null);
      toast.success(`Cleared ${count} ${scope} ${count === 1 ? "entry" : "entries"}`);
      await loadData();
    } catch (e) {
      toast.error(`Clear ${scope} failed: ${e}`);
    } finally {
      setClearingScope(false);
    }
  };

  const handleGenerateThumbnails = async () => {
    if (!selectedClip || generatingThumbnails) return;
    setGeneratingThumbnails(true);
    toast.info("Generating 3 AI viral thumbnail variants...");
    try {
      const res = await invoke<ViralThumbnailsResult>("generate_viral_thumbnails", {
        clipId: selectedClip.id,
      });
      const variants = Array.isArray(res?.variants) ? res.variants : [];
      setThumbnailVariants(variants);
      if (variants.length > 0) {
        toast.success(`Generated ${variants.length} AI thumbnail variants`);
      } else {
        toast.info("No thumbnail variants returned");
      }
    } catch (e) {
      toast.error(`Thumbnail generation failed: ${e}`);
    } finally {
      setGeneratingThumbnails(false);
    }
  };

  const handleSelectThumbnail = async (variant: ViralThumbnailVariant) => {
    if (!selectedClip) return;
    try {
      const res = await invoke<{ clip_id: string; thumbnail_path: string }>("set_clip_thumbnail", {
        clipId: selectedClip.id,
        thumbnailPath: variant.path,
      });
      const chosen = res?.thumbnail_path || variant.path;
      setActiveThumbnailPath(chosen);
      setClips(prev =>
        prev.map(c => (c.id === selectedClip.id ? { ...c, thumbnail_path: chosen } : c))
      );
      toast.success(`Selected "${variant.label}" cover thumbnail`);
    } catch (e) {
      toast.error(`Failed to set thumbnail: ${e}`);
    }
  };

  const handleExportReadyPack = async () => {
    if (!selectedClip || exportingPack) return;
    setExportingPack(true);
    toast.info("Building Ready-to-Post Export Pack (16:9 + 9:16 + peak thumbnail)...");
    try {
      const res = await invoke<ExportPackResult>("export_ready_pack", {
        clipId: selectedClip.id,
        outputDir: null,
        presetId: null,
      });
      setLastExportPack(res);
      const packDir = res.pack_dir || res.folder_path || "";
      const copyBlob = res.caption || [res.caption_text || caption.trim(), (res.hashtags || []).join(" ")].filter(Boolean).join("\n\n").trim();
      if (copyBlob && navigator.clipboard?.writeText) {
        navigator.clipboard.writeText(copyBlob).catch(() => {});
      }
      toast.success(`Export Pack ready in ${packDir || "exports folder"} (caption & hashtags copied)`);
    } catch (e) {
      toast.error(`Export Pack failed: ${e}`);
    } finally {
      setExportingPack(false);
    }
  };

  const scheduled = history.filter(h => h.status === "scheduled");
  const failedEntries = history.filter(h => h.status === "failed");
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
                  <div className="flex items-center justify-between gap-2 flex-wrap">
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
                    <div className="flex gap-1 items-center">
                      <Button
                        variant="secondary"
                        size="sm"
                        className="text-xs h-7"
                        disabled={generatingThumbnails || !selectedClip}
                        onClick={handleGenerateThumbnails}
                      >
                        {generatingThumbnails ? "Generating..." : "Generate AI Thumbnail"}
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        className="text-xs h-7"
                        onClick={() => navigate(`/editor?clipId=${selectedClip.id}`)}
                      >
                        Open in Editor
                      </Button>
                    </div>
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

                {thumbnailVariants.length > 0 && (
                  <div className="space-y-1.5 rounded-md bg-muted/40 border border-border/60 p-2">
                    <div className="flex items-center justify-between text-[11px]">
                      <span className="font-medium">AI Viral Covers (Pick Thumbnail)</span>
                      <span className="text-muted-foreground">1280×720</span>
                    </div>
                    <div className="grid grid-cols-3 gap-1.5">
                      {thumbnailVariants.map(variant => {
                        const isActive = activeThumbnailPath === variant.path;
                        return (
                          <button
                            key={`${variant.style}-${variant.path}`}
                            type="button"
                            onClick={() => handleSelectThumbnail(variant)}
                            className={`text-left rounded overflow-hidden border transition-all ${
                              isActive
                                ? "border-primary ring-2 ring-primary/60 bg-primary/10"
                                : "border-border hover:border-primary/60 bg-background/60"
                            }`}
                          >
                            <div className="aspect-video bg-black overflow-hidden">
                              <img
                                src={convertFileSrc(variant.path)}
                                alt={variant.label}
                                className="w-full h-full object-cover"
                              />
                            </div>
                            <div className="px-1.5 py-1 flex items-center justify-between gap-1 text-[10px]">
                              <span className="font-medium truncate">{variant.label}</span>
                              {isActive && (
                                <Badge variant="default" className="text-[9px] h-4 px-1 shrink-0">Active</Badge>
                              )}
                            </div>
                          </button>
                        );
                      })}
                    </div>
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

                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <label className="text-xs font-medium text-muted-foreground">Caption &amp; Hashtags</label>
                    <div className="flex items-center gap-1.5">
                      {viralBenchmarks && (
                        <Badge variant="secondary" className="text-[10px]">
                          {formatViralSourceLabel(viralBenchmarks.source)}
                        </Badge>
                      )}
                      <Button
                        variant="outline"
                        size="sm"
                        className="h-6 px-2 text-[11px]"
                        disabled={loadingViral}
                        onClick={() => handleApplyViralHooks(false)}
                      >
                        {loadingViral ? "Syncing..." : "Apply Viral Hooks & Hashtags"}
                      </Button>
                    </div>
                  </div>
                  <textarea
                    aria-label="Post Caption"
                    className="w-full text-sm bg-muted border border-border rounded p-2.5 h-24 resize-y"
                    value={caption}
                    onChange={e => setCaption(e.target.value)}
                  />
                  {viralBenchmarks && (
                    <div className="rounded-md bg-muted/40 border border-border/60 p-2 space-y-1.5">
                      <div className="flex items-center justify-between gap-2 text-[11px] text-muted-foreground">
                        <span>
                          Game: <strong className="text-foreground capitalize">{viralBenchmarks.game_id}</strong>
                          {viralBenchmarks.median_duration_s > 0 && ` · Median ${Math.round(viralBenchmarks.median_duration_s)}s`}
                        </span>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-5 px-1.5 text-[10px]"
                          disabled={loadingViral}
                          onClick={() => handleApplyViralHooks(true)}
                        >
                          Refresh Pulse
                        </Button>
                      </div>
                      {viralBenchmarks.top_hooks?.length > 0 && (
                        <div className="flex flex-wrap gap-1">
                          {viralBenchmarks.top_hooks.slice(0, 4).map((hook, i) => (
                            <Button
                              key={i}
                              variant="outline"
                              size="sm"
                              className="h-6 px-2 text-[11px] max-w-full truncate"
                              onClick={() => applyHookIdea(hook)}
                            >
                              + {hook}
                            </Button>
                          ))}
                        </div>
                      )}
                      {viralBenchmarks.hashtags?.length > 0 && (
                        <div className="flex flex-wrap gap-1">
                          {viralBenchmarks.hashtags.slice(0, 8).map((tag, i) => {
                            const formatted = normalizeHashtag(tag);
                            if (!formatted) return null;
                            return (
                              <Badge
                                key={i}
                                variant="outline"
                                className="text-[10px] cursor-pointer hover:bg-muted"
                                onClick={() => {
                                  setCaption(prev =>
                                    prev.toLowerCase().includes(formatted.toLowerCase())
                                      ? prev
                                      : `${prev.trim()} ${formatted}`.trim()
                                  );
                                }}
                              >
                                {formatted}
                              </Badge>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  )}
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

                <div className="flex gap-2 flex-wrap items-center">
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

                {/* Discord Auto-Fit Option */}
                <div className="flex items-center justify-between gap-2 rounded-md bg-muted/40 border border-border/60 px-3 py-2 text-xs">
                  <div>
                    <span className="font-medium">Discord Auto-Fit (&lt; 9.5 MB)</span>
                    <p className="text-[11px] text-muted-foreground">
                      Automatically compresses video for free non-Nitro Discord webhooks.
                    </p>
                  </div>
                  <Switch
                    aria-label="Discord Auto-Fit"
                    checked={discordAutoFit}
                    onCheckedChange={setDiscordAutoFit}
                  />
                </div>

                {/* Batch Schedule All Approved (Postiz) */}
                <div data-testid="ready-to-post-batch" className="rounded-md bg-muted/40 border border-border/60 p-2.5 space-y-2">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <div>
                      <p className="text-xs font-medium">
                        Ready to Post Batch ({approvedClipsCount}{excludedBatchIds.size > 0 ? ` of ${approvedClips.length}` : ""})
                      </p>
                      <p className="text-[11px] text-muted-foreground">
                        Queue approved clips across selected Postiz channels on a steady cadence. Remove any clip below before scheduling.
                      </p>
                    </div>
                    {excludedBatchIds.size > 0 && (
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="h-6 px-2 text-[11px]"
                        onClick={handleRestoreBatchClips}
                      >
                        Restore {excludedBatchIds.size} removed
                      </Button>
                    )}
                  </div>
                  {batchClips.length > 0 && (
                    <div className="max-h-32 overflow-y-auto space-y-1 pr-1">
                      {batchClips.map(clip => (
                        <div
                          key={clip.id}
                          data-testid={`batch-clip-row-${clip.id}`}
                          className="flex items-center justify-between gap-2 rounded bg-background/70 border border-border/50 px-2 py-1 text-[11px]"
                        >
                          <div className="flex items-center gap-1.5 min-w-0">
                            {clip.game_id && (
                              <Badge variant="outline" className="text-[10px] h-4 px-1 shrink-0 capitalize">
                                {clip.game_id}
                              </Badge>
                            )}
                            <span className="truncate">{clip.title ?? "Untitled Clip"}</span>
                          </div>
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            data-testid={`batch-remove-${clip.id}`}
                            aria-label={`Remove ${clip.title ?? "clip"} from batch`}
                            className="h-5 w-5 p-0 text-muted-foreground hover:text-destructive shrink-0"
                            onClick={() => handleExcludeFromBatch(clip.id)}
                          >
                            <X className="h-3 w-3" />
                          </Button>
                        </div>
                      ))}
                    </div>
                  )}
                  <div className="flex items-center gap-2 flex-wrap">
                    <select
                      aria-label="Batch Schedule Cadence"
                      className="text-xs bg-background border border-border rounded px-2 py-1"
                      value={batchCadenceHours}
                      onChange={e => setBatchCadenceHours(Number(e.target.value))}
                    >
                      <option value={12}>Every 12h</option>
                      <option value={24}>Every 24h</option>
                      <option value={48}>Every 48h</option>
                    </select>
                    <label className="flex items-center gap-1.5 text-xs text-muted-foreground">
                      <Switch
                        aria-label="Batch Apply Viral Hooks"
                        checked={batchApplyHooks}
                        onCheckedChange={setBatchApplyHooks}
                      />
                      <span>Apply viral hooks</span>
                    </label>
                    <Button
                      size="sm"
                      variant="secondary"
                      className="text-xs h-7 ml-auto"
                      disabled={batchScheduling || !connected || selectedChannels.length === 0 || approvedClipsCount === 0}
                      onClick={handleBatchScheduleApproved}
                    >
                      {batchScheduling ? "Scheduling..." : "Schedule All Approved"}
                    </Button>
                  </div>
                </div>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Zero-Key Native Export Pack Card (No Postiz / No API Keys Needed) */}
      <Card>
        <CardHeader className="pb-2">
          <div className="flex items-center justify-between flex-wrap gap-2">
            <CardTitle className="text-base">Zero-Key Ready-to-Post Export Pack</CardTitle>
            <Badge variant="secondary" className="text-xs">100% Local · No API Key</Badge>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          <p className="text-xs text-muted-foreground">
            Prefer uploading directly to TikTok, Shorts, or Reels without Postiz or Docker? Export a local folder with 16:9 + 9:16 MP4 renders, peak-frame cover thumbnail (.jpg), and auto-copied caption &amp; hashtags.
          </p>
          <div className="flex items-center gap-2 flex-wrap">
            <select
              aria-label="Export Pack Vertical Layout"
              className="text-xs bg-muted border border-border rounded px-2.5 py-1.5"
              value={packLayout}
              onChange={e => {
                const v = e.target.value;
                if (v === "center" || v === "blur_canvas" || v === "split_focus") {
                  setPackLayout(v);
                }
              }}
            >
              <option value="blur_canvas">9:16 Blur Canvas (Full HUD)</option>
              <option value="center">9:16 Center Crop</option>
              <option value="split_focus">9:16 Split Focus (HUD Inset)</option>
            </select>
            <Button
              size="sm"
              disabled={exportingPack || !selectedClip}
              onClick={handleExportReadyPack}
            >
              {exportingPack ? "Exporting Pack..." : "Export Ready-to-Post Pack"}
            </Button>
            {lastExportPack && (
              <>
                <Button
                  variant="outline"
                  size="sm"
                  className="text-xs"
                  onClick={() => {
                    const dir = lastExportPack.pack_dir || lastExportPack.folder_path;
                    if (dir) invoke("shell_open", { path: dir }).catch(() => {});
                  }}
                >
                  Open Pack Folder
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  className="text-xs"
                  onClick={() => {
                    const txt = lastExportPack.caption || [lastExportPack.caption_text || caption.trim(), (lastExportPack.hashtags || []).join(" ")].filter(Boolean).join("\n\n");
                    navigator.clipboard?.writeText(txt).then(() => toast.success("Copied caption & hashtags")).catch(() => {});
                  }}
                >
                  Copy Caption &amp; Hashtags
                </Button>
              </>
            )}
          </div>
          {lastExportPack && (
            <div className="rounded-md bg-muted/40 border border-border/60 p-2.5 text-xs space-y-1">
              <p className="font-mono text-[11px] truncate" title={lastExportPack.pack_dir || lastExportPack.folder_path || ""}>
                Folder: {lastExportPack.pack_dir || lastExportPack.folder_path || "Exported"}
              </p>
              <div className="flex flex-wrap gap-1.5">
                {(lastExportPack.landscape_path || (lastExportPack.files || []).some(f => f.includes("16x9"))) && (
                  <Badge variant="outline" className="text-[10px]">16:9 MP4</Badge>
                )}
                {(lastExportPack.vertical_path || (lastExportPack.files || []).some(f => f.includes("9x16"))) && (
                  <Badge variant="outline" className="text-[10px]">9:16 MP4</Badge>
                )}
                {(lastExportPack.thumbnail_path || (lastExportPack.files || []).some(f => f.endsWith(".jpg"))) && (
                  <Badge variant="outline" className="text-[10px]">Peak Cover .jpg</Badge>
                )}
                {(lastExportPack.files || []).length > 0 && (
                  <Badge variant="secondary" className="text-[10px]">{lastExportPack.files?.length} files</Badge>
                )}
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Distribution Queue Controls */}
      <div className="flex items-center justify-between gap-2 flex-wrap">
        <h3 className="text-sm font-semibold text-muted-foreground">
          Distribution Queue &amp; History ({history.length})
        </h3>
        <div className="flex items-center gap-2 flex-wrap">
          {confirmClearScope === "scheduled" ? (
            <div className="flex items-center gap-1">
              <Button
                data-testid="clear-scheduled-confirm-btn"
                variant="destructive"
                size="sm"
                className="h-7 px-2.5 text-xs"
                disabled={clearingScope}
                onClick={() => handleClearQueue("scheduled")}
              >
                {clearingScope ? "Clearing..." : `Confirm Clear Scheduled (${scheduled.length})`}
              </Button>
              <Button
                variant="ghost"
                size="sm"
                className="h-7 px-2 text-xs"
                disabled={clearingScope}
                onClick={() => setConfirmClearScope(null)}
              >
                Cancel
              </Button>
            </div>
          ) : (
            <Button
              data-testid="clear-scheduled-btn"
              variant="outline"
              size="sm"
              className="h-7 px-2.5 text-xs"
              disabled={scheduled.length === 0 || clearingScope}
              onClick={() => handleClearQueue("scheduled")}
            >
              Clear Scheduled ({scheduled.length})
            </Button>
          )}
          {confirmClearScope === "failed" ? (
            <div className="flex items-center gap-1">
              <Button
                data-testid="clear-failed-confirm-btn"
                variant="destructive"
                size="sm"
                className="h-7 px-2.5 text-xs"
                disabled={clearingScope}
                onClick={() => handleClearQueue("failed")}
              >
                {clearingScope ? "Clearing..." : `Confirm Clear Failed (${failedEntries.length})`}
              </Button>
              <Button
                variant="ghost"
                size="sm"
                className="h-7 px-2 text-xs"
                disabled={clearingScope}
                onClick={() => setConfirmClearScope(null)}
              >
                Cancel
              </Button>
            </div>
          ) : (
            <Button
              data-testid="clear-failed-btn"
              variant="outline"
              size="sm"
              className="h-7 px-2.5 text-xs"
              disabled={failedEntries.length === 0 || clearingScope}
              onClick={() => handleClearQueue("failed")}
            >
              Clear Failed ({failedEntries.length})
            </Button>
          )}
        </div>
      </div>

      {/* Scheduled Queue */}
      {scheduled.length > 0 && (
        <div className="space-y-2.5">
          <h3 className="text-sm font-semibold text-muted-foreground">Scheduled ({scheduled.length})</h3>
          {scheduled.map(entry => {
            const isRescheduling = reschedulingId === entry.id;
            return (
              <Card key={entry.id} data-testid={`dist-scheduled-row-${entry.id}`}>
                <CardContent className="py-3 space-y-2">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <div className="flex items-center gap-2 min-w-0">
                      <Badge variant="outline" className="capitalize">{entry.platform}</Badge>
                      <span className="text-sm truncate">{entry.clip_title ?? entry.clip_id}</span>
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <span className="text-xs text-muted-foreground mr-1">{entry.scheduled_at ?? "Pending"}</span>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        data-testid={`dist-reschedule-btn-${entry.id}`}
                        className="h-7 px-2 text-xs gap-1"
                        onClick={() => (isRescheduling ? setReschedulingId(null) : handleStartReschedule(entry))}
                      >
                        <CalendarClock className="h-3 w-3" />
                        Reschedule
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        data-testid={`dist-remove-btn-${entry.id}`}
                        className="h-7 px-2 text-xs text-muted-foreground hover:text-destructive gap-1"
                        onClick={() => handleRemoveEntry(entry.id)}
                      >
                        <Trash2 className="h-3 w-3" />
                        Remove
                      </Button>
                    </div>
                  </div>
                  {isRescheduling && (
                    <div className="flex items-center gap-2 flex-wrap pt-1 border-t border-border/50">
                      <input
                        type="datetime-local"
                        aria-label="Reschedule Date Time"
                        data-testid={`dist-reschedule-input-${entry.id}`}
                        className="text-xs bg-muted border border-border rounded px-2 py-1"
                        value={rescheduleValue}
                        onChange={e => setRescheduleValue(e.target.value)}
                      />
                      <Button
                        type="button"
                        size="sm"
                        data-testid={`dist-reschedule-save-${entry.id}`}
                        className="h-7 px-2.5 text-xs gap-1"
                        disabled={savingReschedule}
                        onClick={() => handleSaveReschedule(entry.id)}
                      >
                        <Check className="h-3 w-3" />
                        {savingReschedule ? "Saving..." : "Save"}
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="h-7 px-2 text-xs"
                        disabled={savingReschedule}
                        onClick={() => setReschedulingId(null)}
                      >
                        Cancel
                      </Button>
                    </div>
                  )}
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}

      {/* Failed Queue */}
      {failedEntries.length > 0 && (
        <div className="space-y-2.5">
          <h3 className="text-sm font-semibold text-red-400">Failed ({failedEntries.length})</h3>
          {failedEntries.map(entry => {
            const isRescheduling = reschedulingId === entry.id;
            return (
              <Card key={entry.id} data-testid={`dist-failed-row-${entry.id}`} className="border-red-500/25">
                <CardContent className="py-3 space-y-2">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <div className="flex items-center gap-2 min-w-0">
                      <Badge variant="destructive" className="capitalize">{entry.platform}</Badge>
                      <span className="text-sm truncate">{entry.clip_title ?? entry.clip_id}</span>
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        data-testid={`dist-reschedule-btn-${entry.id}`}
                        className="h-7 px-2 text-xs gap-1"
                        onClick={() => (isRescheduling ? setReschedulingId(null) : handleStartReschedule(entry))}
                      >
                        <CalendarClock className="h-3 w-3" />
                        Reschedule
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        data-testid={`dist-remove-btn-${entry.id}`}
                        className="h-7 px-2 text-xs text-muted-foreground hover:text-destructive gap-1"
                        onClick={() => handleRemoveEntry(entry.id)}
                      >
                        <Trash2 className="h-3 w-3" />
                        Remove
                      </Button>
                    </div>
                  </div>
                  {isRescheduling && (
                    <div className="flex items-center gap-2 flex-wrap pt-1 border-t border-border/50">
                      <input
                        type="datetime-local"
                        aria-label="Reschedule Date Time"
                        data-testid={`dist-reschedule-input-${entry.id}`}
                        className="text-xs bg-muted border border-border rounded px-2 py-1"
                        value={rescheduleValue}
                        onChange={e => setRescheduleValue(e.target.value)}
                      />
                      <Button
                        type="button"
                        size="sm"
                        data-testid={`dist-reschedule-save-${entry.id}`}
                        className="h-7 px-2.5 text-xs gap-1"
                        disabled={savingReschedule}
                        onClick={() => handleSaveReschedule(entry.id)}
                      >
                        <Check className="h-3 w-3" />
                        {savingReschedule ? "Saving..." : "Save"}
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="h-7 px-2 text-xs"
                        disabled={savingReschedule}
                        onClick={() => setReschedulingId(null)}
                      >
                        Cancel
                      </Button>
                    </div>
                  )}
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}

      {/* Drafts */}
      {drafts.length > 0 && (
        <div className="space-y-2.5">
          <h3 className="text-sm font-semibold text-muted-foreground">Saved Drafts ({drafts.length})</h3>
          {drafts.map(entry => {
            const isRescheduling = reschedulingId === entry.id;
            return (
              <Card key={entry.id} className="bg-muted/30">
                <CardContent className="py-2.5 space-y-2 text-xs">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <div className="flex items-center gap-2 min-w-0">
                      <Badge variant="secondary" className="capitalize">{entry.platform}</Badge>
                      <span className="truncate">{entry.clip_title ?? entry.clip_id}</span>
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <span className="text-muted-foreground mr-1">Draft in Postiz</span>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        data-testid={`dist-reschedule-btn-${entry.id}`}
                        className="h-6 px-2 text-[11px] gap-1"
                        onClick={() => (isRescheduling ? setReschedulingId(null) : handleStartReschedule(entry))}
                      >
                        <CalendarClock className="h-3 w-3" />
                        Reschedule
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        data-testid={`dist-remove-btn-${entry.id}`}
                        className="h-6 px-2 text-[11px] text-muted-foreground hover:text-destructive gap-1"
                        onClick={() => handleRemoveEntry(entry.id)}
                      >
                        <Trash2 className="h-3 w-3" />
                        Remove
                      </Button>
                    </div>
                  </div>
                  {isRescheduling && (
                    <div className="flex items-center gap-2 flex-wrap pt-1 border-t border-border/50">
                      <input
                        type="datetime-local"
                        aria-label="Reschedule Date Time"
                        className="text-xs bg-muted border border-border rounded px-2 py-1"
                        value={rescheduleValue}
                        onChange={e => setRescheduleValue(e.target.value)}
                      />
                      <Button
                        type="button"
                        size="sm"
                        className="h-6 px-2 text-[11px] gap-1"
                        disabled={savingReschedule}
                        onClick={() => handleSaveReschedule(entry.id)}
                      >
                        <Check className="h-3 w-3" />
                        Save
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="h-6 px-2 text-[11px]"
                        onClick={() => setReschedulingId(null)}
                      >
                        Cancel
                      </Button>
                    </div>
                  )}
                </CardContent>
              </Card>
            );
          })}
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
                  <th className="text-right px-3 py-2 text-xs font-medium">Actions</th>
                </tr>
              </thead>
              <tbody>
                {posted.map(entry => {
                  let views = 0, likes = 0;
                  try { const d = JSON.parse(entry.engagement_data || "{}"); views = d.views || 0; likes = d.likes || 0; } catch {}
                  const isRescheduling = reschedulingId === entry.id;
                  return (
                    <tr key={entry.id} className="border-t border-border/50">
                      <td className="px-3 py-2 text-xs">{entry.clip_title ?? entry.clip_id}</td>
                      <td className="px-3 py-2 text-xs"><Badge variant="outline" className="text-xs capitalize">{entry.platform}</Badge></td>
                      <td className="px-3 py-2 text-xs text-muted-foreground">{entry.posted_at ?? "-"}</td>
                      <td className="px-3 py-2 text-xs text-right">{views.toLocaleString()}</td>
                      <td className="px-3 py-2 text-xs text-right">{likes.toLocaleString()}</td>
                      <td className="px-3 py-2 text-xs text-right">
                        {isRescheduling ? (
                          <div className="inline-flex items-center gap-1 justify-end">
                            <input
                              type="datetime-local"
                              aria-label="Reschedule Date Time"
                              className="text-[11px] bg-muted border border-border rounded px-1.5 py-0.5"
                              value={rescheduleValue}
                              onChange={e => setRescheduleValue(e.target.value)}
                            />
                            <Button
                              type="button"
                              size="sm"
                              className="h-6 px-2 text-[11px]"
                              disabled={savingReschedule}
                              onClick={() => handleSaveReschedule(entry.id)}
                            >
                              Save
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              className="h-6 px-1.5 text-[11px]"
                              onClick={() => setReschedulingId(null)}
                            >
                              Cancel
                            </Button>
                          </div>
                        ) : (
                          <div className="inline-flex items-center gap-1 justify-end">
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              data-testid={`dist-reschedule-btn-${entry.id}`}
                              className="h-6 px-2 text-[11px]"
                              onClick={() => handleStartReschedule(entry)}
                            >
                              Reschedule
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="sm"
                              data-testid={`dist-remove-btn-${entry.id}`}
                              className="h-6 px-2 text-[11px] text-muted-foreground hover:text-destructive"
                              onClick={() => handleRemoveEntry(entry.id)}
                            >
                              Remove
                            </Button>
                          </div>
                        )}
                      </td>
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
