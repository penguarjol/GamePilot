import { useState, useEffect, useCallback } from "react";
import { invoke } from "@tauri-apps/api/core";

function ClipProcessingStatus() {
  const [status, setStatus] = useState<"checking" | "active" | "unavailable">("checking");

  const check = useCallback(async () => {
    try {
      const s = await invoke<Record<string, unknown>>("get_sidecar_status");
      setStatus(s.running ? "active" : "unavailable");
    } catch {
      setStatus("unavailable");
    }
  }, []);

  useEffect(() => { check(); const i = setInterval(check, 15000); return () => clearInterval(i); }, [check]);

  return (
    <div className="flex items-center justify-between">
      <div>
        <p className="text-sm font-medium">Clip Processing Engine</p>
        <p className="text-xs text-muted-foreground">Detects highlights, scores clips, and renders exports</p>
      </div>
      <div className="flex items-center gap-2">
        <div className={`w-2 h-2 rounded-full ${status === "active" ? "bg-green-500" : status === "unavailable" ? "bg-red-500" : "bg-yellow-500"}`} />
        <span className="text-xs text-muted-foreground">
          {status === "active" ? "Active" : status === "unavailable" ? "Unavailable" : "Checking..."}
        </span>
        {status === "unavailable" && (
          <button className="text-xs text-primary hover:underline" onClick={async () => {
            try {
              setStatus("checking");
              await invoke("restart_sidecar_cmd");
              setTimeout(check, 2000);
            } catch { setStatus("unavailable"); }
          }}>Retry</button>
        )}
      </div>
    </div>
  );
}
import { getVersion } from "@tauri-apps/api/app";
import { save } from "@tauri-apps/plugin-dialog";
import { writeTextFile } from "@tauri-apps/plugin-fs";
import { revealItemInDir } from "@tauri-apps/plugin-opener";
import { toast } from "sonner";
import { useInvoke } from "@/hooks/useInvoke";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { Separator } from "@/components/ui/separator";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
  DialogFooter,
  DialogClose,
} from "@/components/ui/dialog";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { IgnoreRule, OptimizationAction } from "@/types";

export function Settings() {
  const [theme, setTheme] = useState<"dark" | "light">("dark");
  const [appVersion, setAppVersion] = useState<string>("...");
  const [exporting, setExporting] = useState(false);
  const [discordWebhookUrl, setDiscordWebhookUrl] = useState("");
  const [discordSaving, setDiscordSaving] = useState(false);
  const [discordTesting, setDiscordTesting] = useState(false);
  const [privacyProcessScanning, setPrivacyProcessScanning] = useState(true);
  const [privacySessionTracking, setPrivacySessionTracking] = useState(true);
  const [privacyModAnalysis, setPrivacyModAnalysis] = useState(true);
  const [privacyScreenCapture, setPrivacyScreenCapture] = useState(false);
  const [ollamaUrl, setOllamaUrl] = useState("http://localhost:11434");
  const [watchFolders, setWatchFolders] = useState<string[]>([]);
  const [parallelWorkers, setParallelWorkers] = useState<number>(2);
  const [smartWhisper, setSmartWhisper] = useState<boolean>(true);
  const [autoPauseWhileGaming, setAutoPauseWhileGaming] = useState<boolean>(false);
  const [postizUrl, setPostizUrl] = useState("https://api.postiz.com");
  const [postizApiKey, setPostizApiKey] = useState("");
  const [giphyApiKey, setGiphyApiKey] = useState("");
  const [scrapebadgerApiKey, setScrapebadgerApiKey] = useState("");
  const [freesoundApiKey, setFreesoundApiKey] = useState("");
  const [activeSkill, setActiveSkill] = useState("default-gaming");
  const [skills, setSkills] = useState<Array<{ id: string; name: string; description: string; content: string; path: string; builtin: boolean }>>([]);
  const [editingSkillId, setEditingSkillId] = useState<string>("default-gaming");
  const [skillDraft, setSkillDraft] = useState<string>("");
  const [newSkillName, setNewSkillName] = useState<string>("");
  const [unloadingAi, setUnloadingAi] = useState(false);
  const ignoreRules = useInvoke<IgnoreRule[]>("get_ignore_rules");
  const history = useInvoke<OptimizationAction[]>("get_optimization_history");

  const loadSkills = useCallback(async (preferredId?: string) => {
    try {
      const list = await invoke<Array<{ id: string; name: string; description: string; content: string; path: string; builtin: boolean }>>("list_processing_skills");
      setSkills(list);
      const targetId = preferredId || editingSkillId;
      const found = list.find(s => s.id === targetId) || list[0];
      if (found) {
        setEditingSkillId(found.id);
        setSkillDraft(found.content);
      }
    } catch { /* ignore */ }
  }, [editingSkillId]);

  const initClipperConfig = useCallback(async () => {
    try {
      const cfg = await invoke<Record<string, unknown>>("get_clipper_config");
      if (typeof cfg.ollama_url === "string" && cfg.ollama_url) setOllamaUrl(cfg.ollama_url);
      if (typeof cfg.postiz_url === "string" && cfg.postiz_url) setPostizUrl(cfg.postiz_url);
      if (typeof cfg.postiz_api_key === "string") setPostizApiKey(cfg.postiz_api_key);
      if (typeof cfg.giphy_api_key === "string") setGiphyApiKey(cfg.giphy_api_key);
      if (typeof cfg.scrapebadger_api_key === "string") setScrapebadgerApiKey(cfg.scrapebadger_api_key);
      if (typeof cfg.freesound_api_key === "string") setFreesoundApiKey(cfg.freesound_api_key);
      if (typeof cfg.active_skill === "string" && cfg.active_skill) {
        setActiveSkill(cfg.active_skill);
        loadSkills(cfg.active_skill);
      } else {
        loadSkills();
      }
      if (typeof cfg.parallel_workers === "number") setParallelWorkers(cfg.parallel_workers);
      if (typeof cfg.smart_whisper === "boolean") setSmartWhisper(cfg.smart_whisper);
      if (typeof cfg.auto_pause_while_gaming === "boolean") setAutoPauseWhileGaming(cfg.auto_pause_while_gaming);
      if (Array.isArray(cfg.watch_folders)) {
        const normalized = (cfg.watch_folders as unknown[])
          .map(f => typeof f === "string" ? f : (typeof f === "object" && f !== null && "path" in f ? String((f as { path: unknown }).path) : ""))
          .filter(Boolean);
        setWatchFolders(normalized);
      }
    } catch {
      loadSkills();
    }
  }, [loadSkills]);

  useEffect(() => {
    ignoreRules.execute();
    history.execute();
    initTheme();
    initDiscordWebhook();
    initPrivacyPrefs();
    initClipperConfig();
    getVersion().then(setAppVersion).catch(() => setAppVersion("unknown"));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const initTheme = async () => {
    try {
      const savedTheme = await invoke<string | null>("get_preference", { key: "theme" });
      if (savedTheme === "light" || savedTheme === "dark") {
        setTheme(savedTheme);
      }
    } catch { /* preferences may not be initialized yet */ }
  };

  const toggleTheme = async () => {
    const next = theme === "dark" ? "light" : "dark";
    setTheme(next);
    document.documentElement.classList.toggle("dark", next === "dark");
    await invoke("set_preference", { key: "theme", value: next });
  };

  const initDiscordWebhook = async () => {
    try {
      const saved = await invoke<string | null>("get_preference", { key: "discord_webhook_url" });
      if (saved) setDiscordWebhookUrl(saved);
    } catch { /* preference may not exist yet */ }
  };

  const initPrivacyPrefs = async () => {
    try {
      const ps = await invoke<string | null>("get_preference", { key: "privacy_process_scanning" });
      if (ps !== null) setPrivacyProcessScanning(ps !== "false");
      const st = await invoke<string | null>("get_preference", { key: "privacy_session_tracking" });
      if (st !== null) setPrivacySessionTracking(st !== "false");
      const ma = await invoke<string | null>("get_preference", { key: "privacy_mod_analysis" });
      if (ma !== null) setPrivacyModAnalysis(ma !== "false");
      const sc = await invoke<string | null>("get_preference", { key: "privacy_screen_capture" });
      if (sc !== null) setPrivacyScreenCapture(sc === "true");
    } catch { /* preferences may not be initialized yet */ }
  };

  const setPrivacyPref = async (key: string, value: boolean, setter: (v: boolean) => void) => {
    setter(value);
    try {
      await invoke("set_preference", { key, value: String(value) });
    } catch (err) {
      toast.error(`Failed to save preference: ${err}`);
      setter(!value);
    }
  };

  const saveDiscordWebhook = async () => {
    setDiscordSaving(true);
    try {
      await invoke("set_preference", { key: "discord_webhook_url", value: discordWebhookUrl });
      toast.success("Discord webhook URL saved");
    } catch (err) {
      toast.error(String(err));
    } finally {
      setDiscordSaving(false);
    }
  };

  const testDiscordWebhook = async () => {
    if (!discordWebhookUrl.trim()) return;
    setDiscordTesting(true);
    try {
      await invoke("test_discord_webhook", { webhookUrl: discordWebhookUrl.trim() });
      toast.success("Test message sent to Discord");
    } catch (err) {
      toast.error(`Test failed: ${err}`);
    } finally {
      setDiscordTesting(false);
    }
  };

  const removeRule = async (ruleId: string) => {
    try {
      await invoke("remove_ignore_rule", { ruleId });
      await ignoreRules.execute();
      toast.success("Rule removed");
    } catch (err) {
      toast.error(String(err));
    }
  };

  const deleteAllData = async () => {
    try {
      await invoke("delete_all_data");
      await history.execute();
      toast.success("All data deleted");
    } catch (err) {
      toast.error(String(err));
    }
  };

  const exportData = async () => {
    setExporting(true);
    try {
      const data = await invoke<Record<string, unknown>>("export_user_data");
      const filePath = await save({
        defaultPath: `gamepilot-export-${new Date().toISOString().slice(0, 10)}.json`,
        filters: [{ name: "JSON", extensions: ["json"] }],
      });
      if (filePath) {
        await writeTextFile(filePath, JSON.stringify(data, null, 2));
        toast.success("Data exported");
      }
    } catch (err) {
      toast.error(String(err));
    } finally {
      setExporting(false);
    }
  };

  const formatDate = (iso: string) => {
    try {
      return new Date(iso).toLocaleString(undefined, {
        dateStyle: "medium",
        timeStyle: "short",
      });
    } catch {
      return iso;
    }
  };

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold tracking-tight">Settings</h1>

      {/* Clipper */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between space-y-0">
          <CardTitle>Clip Processing</CardTitle>
          <Button
            variant="outline"
            size="sm"
            disabled={unloadingAi}
            onClick={async () => {
              setUnloadingAi(true);
              try {
                const res = await invoke<{ whisper_freed?: boolean; ollama_unloaded?: string[] }>("unload_ai_resources");
                const models = (res?.ollama_unloaded || []).join(", ");
                toast.success(
                  models
                    ? `Freed RAM/VRAM (unloaded ${models})`
                    : "AI models unloaded & memory reclaimed"
                );
              } catch (e) {
                toast.error(`Cleanup failed: ${e}`);
              } finally {
                setUnloadingAi(false);
              }
            }}
          >
            {unloadingAi ? "Freeing RAM..." : "Unload AI Models (Free RAM)"}
          </Button>
        </CardHeader>
        <CardContent className="space-y-4">
          <ClipProcessingStatus />
          <p className="text-xs text-muted-foreground">
            Whisper speech recognition downloads automatically on first use. Ollama and Whisper models automatically unload after processing finishes so RAM and VRAM stay free while gaming.
          </p>

          <Separator />

          <div>
            <p className="text-sm font-medium">Ollama (Local AI Scoring)</p>
            <p className="text-xs text-muted-foreground mb-2">
              Scores highlights, explains rationale, and pre-renders AI edits locally. Install from ollama.com, then run: ollama pull qwen3:8b
            </p>
            <div className="flex gap-2">
              <input
                type="text"
                aria-label="Ollama URL"
                className="flex-1 text-sm bg-muted border border-border rounded px-3 py-1.5"
                value={ollamaUrl}
                onChange={e => setOllamaUrl(e.target.value)}
                onBlur={async () => {
                  try {
                    await invoke("set_clipper_config", { key: "ollama_url", value: ollamaUrl.trim() || "http://localhost:11434" });
                    toast.success("Ollama URL saved");
                  } catch {}
                }}
              />
              <Button variant="outline" size="sm" onClick={async () => {
                const targetUrl = ollamaUrl.trim() || "http://localhost:11434";
                try {
                  await invoke("set_clipper_config", { key: "ollama_url", value: targetUrl });
                  const result = await invoke<Record<string, unknown>>("test_ollama", { url: targetUrl });
                  const modelList = (result.models || result.Models || []) as Array<Record<string, string>>;
                  const names = modelList.map(m => m.name || m.model || "unknown").filter(Boolean).join(", ");
                  if (modelList.length > 0) {
                    toast.success(`Ollama connected. ${modelList.length} model${modelList.length > 1 ? "s" : ""}: ${names}`);
                  } else {
                    toast.warning("Ollama connected but no models found. Run: ollama pull qwen3:8b");
                  }
                } catch (e) { toast.error(`Cannot reach Ollama: ${e}`); }
              }}>Test</Button>
            </div>
          </div>

          <Separator />

          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2">
              <div>
                <p className="text-sm font-medium">Watch Folders (Recursive Multi-Game)</p>
                <p className="text-xs text-muted-foreground">
                  Point at a parent recording folder (e.g. Medal\Clips) to automatically watch all game subfolders recursively.
                </p>
              </div>
              <div className="flex items-center gap-2">
                <label className="text-xs text-muted-foreground">Parallel:</label>
                <select
                  aria-label="Parallel Workers"
                  className="text-xs bg-muted border border-border rounded px-2 py-1"
                  value={parallelWorkers}
                  onChange={async (e) => {
                    const n = Number(e.target.value) || 2;
                    setParallelWorkers(n);
                    try {
                      await invoke("set_clipper_config", { key: "parallel_workers", value: String(n) });
                      toast.success(`Parallel workers set to ${n}`);
                    } catch {}
                  }}
                >
                  <option value={1}>1 video</option>
                  <option value={2}>2 parallel</option>
                  <option value={3}>3 parallel</option>
                  <option value={4}>4 parallel</option>
                </select>
                <Button variant="outline" size="sm" onClick={async () => {
                  try {
                    const folder = await (await import("@tauri-apps/plugin-dialog")).open({ directory: true });
                    if (typeof folder === "string" && folder.trim()) {
                      const next = Array.from(new Set([...watchFolders, folder.trim()]));
                      setWatchFolders(next);
                      await invoke("set_clipper_config", { key: "watch_folders", value: JSON.stringify(next) });
                      toast.success(`Watch folder added: ${folder}`);
                    }
                  } catch (e) { toast.error(`Failed: ${e}`); }
                }}>Add Folder</Button>
              </div>
            </div>
            {watchFolders.length > 0 ? (
              <div className="space-y-1.5">
                {watchFolders.map(folder => (
                  <div key={folder} className="flex items-center justify-between bg-muted/60 rounded px-3 py-1.5 text-xs">
                    <span className="font-mono truncate">{folder}</span>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="text-xs h-6 px-2 text-destructive"
                      onClick={async () => {
                        const next = watchFolders.filter(f => f !== folder);
                        setWatchFolders(next);
                        try {
                          await invoke("set_clipper_config", { key: "watch_folders", value: JSON.stringify(next) });
                          toast.success("Watch folder removed");
                        } catch {}
                      }}
                    >
                      Remove
                    </Button>
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-xs text-muted-foreground italic">No watch folders configured yet.</p>
            )}
          </div>

          <Separator />

          <div className="space-y-3">
            <div className="flex items-center justify-between gap-4">
              <div>
                <p className="text-sm font-medium">Smart Whisper for Long VODs (&gt;10 min)</p>
                <p className="text-xs text-muted-foreground">
                  Transcribe ±25s windows around audio/scene activity on long recordings instead of silent stretches (5x–8x faster on 1–2h VODs). Short clips always transcribe in full.
                </p>
              </div>
              <Switch
                aria-label="Smart Whisper for Long VODs"
                checked={smartWhisper}
                onCheckedChange={async (checked) => {
                  setSmartWhisper(checked);
                  try {
                    await invoke("set_clipper_config", { key: "smart_whisper", value: String(checked) });
                    toast.success(`Smart Whisper ${checked ? "enabled" : "disabled"}`);
                  } catch {}
                }}
              />
            </div>

            <div className="flex items-center justify-between gap-4">
              <div>
                <p className="text-sm font-medium">Auto-Pause Queue While Gaming</p>
                <p className="text-xs text-muted-foreground">
                  Automatically hold queued batch recordings while a game is running so GPU/CPU stays free for FPS. Resumes automatically when your match ends.
                </p>
              </div>
              <Switch
                aria-label="Auto-Pause Queue While Gaming"
                checked={autoPauseWhileGaming}
                onCheckedChange={async (checked) => {
                  setAutoPauseWhileGaming(checked);
                  try {
                    await invoke("set_clipper_config", { key: "auto_pause_while_gaming", value: String(checked) });
                    toast.success(`Auto-pause while gaming ${checked ? "enabled" : "disabled"}`);
                  } catch {}
                }}
              />
            </div>
          </div>

          <Separator />

          <div className="space-y-2">
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <div>
                <p className="text-sm font-medium">AI Processing Skills (.md Profiles)</p>
                <p className="text-xs text-muted-foreground">
                  Control how Ollama/Qwen3 grades clips, chooses themes, and suggests edits using editable Markdown skill files.
                </p>
              </div>
              <select
                aria-label="Active Processing Skill"
                className="text-xs bg-muted border border-border rounded px-2 py-1"
                value={activeSkill}
                onChange={async (e) => {
                  const id = e.target.value;
                  setActiveSkill(id);
                  const found = skills.find(s => s.id === id);
                  if (found) {
                    setEditingSkillId(found.id);
                    setSkillDraft(found.content);
                  }
                  try {
                    await invoke("set_clipper_config", { key: "active_skill", value: id });
                    toast.success(`Active AI skill: ${found?.name ?? id}`);
                  } catch {}
                }}
              >
                {skills.map(s => (
                  <option key={s.id} value={s.id}>{s.name}</option>
                ))}
              </select>
            </div>
            <textarea
              aria-label="Skill File Content"
              className="w-full font-mono text-xs bg-muted border border-border rounded p-2.5 h-32 resize-y"
              value={skillDraft}
              onChange={e => setSkillDraft(e.target.value)}
            />
            <div className="flex items-center gap-2 flex-wrap">
              <Button
                variant="outline"
                size="sm"
                className="text-xs"
                onClick={async () => {
                  try {
                    await invoke("save_processing_skill", { id: editingSkillId, content: skillDraft });
                    await loadSkills(editingSkillId);
                    toast.success(`Saved skill "${editingSkillId}.md"`);
                  } catch (e) { toast.error(`Save failed: ${e}`); }
                }}
              >
                Save Skill
              </Button>
              <input
                type="text"
                aria-label="New Skill Name"
                className="text-xs bg-muted border border-border rounded px-2 py-1 w-44"
                placeholder="New skill id (e.g. valorant-ace)"
                value={newSkillName}
                onChange={e => setNewSkillName(e.target.value)}
              />
              <Button
                variant="ghost"
                size="sm"
                className="text-xs"
                onClick={async () => {
                  if (!newSkillName.trim()) return;
                  try {
                    const created = await invoke<{ id: string }>("save_processing_skill", {
                      id: newSkillName.trim(),
                      content: `# ${newSkillName.trim()}\n\n## Goal\nCustom grading instructions for this game or style.\n\n## Rules\n- Describe what makes a clip standalone vs montage here.\n`,
                    });
                    setNewSkillName("");
                    setActiveSkill(created.id);
                    await invoke("set_clipper_config", { key: "active_skill", value: created.id });
                    await loadSkills(created.id);
                    toast.success(`Created skill "${created.id}.md"`);
                  } catch (e) { toast.error(`Create failed: ${e}`); }
                }}
              >
                Create Custom Skill
              </Button>
            </div>
          </div>

          <Separator />

          <div>
            <p className="text-sm font-medium">Social Posting (Self-Hosted or Cloud Postiz)</p>
            <p className="text-xs text-muted-foreground mb-2">
              Point at your own free self-hosted Postiz Docker instance (e.g. http://localhost:5000) or Postiz Cloud to schedule posts.
            </p>
            <div className="space-y-2">
              <div className="flex gap-2">
                <input
                  type="text"
                  aria-label="Postiz URL"
                  className="flex-1 text-sm bg-muted border border-border rounded px-3 py-1.5"
                  placeholder="Postiz instance URL (e.g. http://localhost:5000)"
                  value={postizUrl}
                  onChange={e => setPostizUrl(e.target.value)}
                  onBlur={async () => { try { await invoke("set_clipper_config", { key: "postiz_url", value: postizUrl.trim() }); } catch {} }}
                />
                <Button variant="outline" size="sm" onClick={async () => {
                  try {
                    await invoke("set_clipper_config", { key: "postiz_url", value: postizUrl.trim() });
                    await invoke("set_clipper_config", { key: "postiz_api_key", value: postizApiKey.trim() });
                    toast.success("Postiz settings saved");
                  } catch (e) { toast.error(`Save failed: ${e}`); }
                }}>Save</Button>
              </div>
              <input
                type="password"
                aria-label="Postiz API Key"
                className="w-full text-sm bg-muted border border-border rounded px-3 py-1.5"
                placeholder="Postiz API key"
                value={postizApiKey}
                onChange={e => setPostizApiKey(e.target.value)}
                onBlur={async () => { try { await invoke("set_clipper_config", { key: "postiz_api_key", value: postizApiKey.trim() }); } catch {} }}
              />
            </div>
          </div>

          <Separator />

          <div>
            <p className="text-sm font-medium">Editor Media API Keys (Optional)</p>
            <p className="text-xs text-muted-foreground mb-2">
              For GIPHY GIFs & Stickers, Freesound free CC audio, and optional ScrapeBadger TikTok trending sounds in the Editor.
            </p>
            <div className="space-y-2">
              <div className="flex gap-2">
                <input
                  type="text"
                  aria-label="GIPHY API key"
                  className="flex-1 text-sm bg-muted border border-border rounded px-3 py-1.5"
                  placeholder="GIPHY API key (free at developers.giphy.com)"
                  value={giphyApiKey}
                  onChange={e => setGiphyApiKey(e.target.value)}
                  onBlur={async () => { try { await invoke("set_clipper_config", { key: "giphy_api_key", value: giphyApiKey.trim() }); } catch {} }}
                />
                <Button variant="outline" size="sm" onClick={async () => {
                  try {
                    await invoke("set_clipper_config", { key: "giphy_api_key", value: giphyApiKey.trim() });
                    toast.success("GIPHY API key saved");
                  } catch (e) { toast.error(`Save failed: ${e}`); }
                }}>Save</Button>
              </div>
              <div className="flex gap-2">
                <input
                  type="text"
                  aria-label="ScrapeBadger API key"
                  className="flex-1 text-sm bg-muted border border-border rounded px-3 py-1.5"
                  placeholder="ScrapeBadger API key (optional TikTok trending sounds)"
                  value={scrapebadgerApiKey}
                  onChange={e => setScrapebadgerApiKey(e.target.value)}
                  onBlur={async () => { try { await invoke("set_clipper_config", { key: "scrapebadger_api_key", value: scrapebadgerApiKey.trim() }); } catch {} }}
                />
                <Button variant="outline" size="sm" onClick={async () => {
                  try {
                    await invoke("set_clipper_config", { key: "scrapebadger_api_key", value: scrapebadgerApiKey.trim() });
                    toast.success("ScrapeBadger API key saved");
                  } catch (e) { toast.error(`Save failed: ${e}`); }
                }}>Save</Button>
              </div>
              <div className="flex gap-2">
                <input
                  type="text"
                  aria-label="Freesound API key"
                  className="flex-1 text-sm bg-muted border border-border rounded px-3 py-1.5"
                  placeholder="Freesound API key (free CC sound effects at freesound.org)"
                  value={freesoundApiKey}
                  onChange={e => setFreesoundApiKey(e.target.value)}
                  onBlur={async () => { try { await invoke("set_clipper_config", { key: "freesound_api_key", value: freesoundApiKey.trim() }); } catch {} }}
                />
                <Button variant="outline" size="sm" onClick={async () => {
                  try {
                    await invoke("set_clipper_config", { key: "freesound_api_key", value: freesoundApiKey.trim() });
                    toast.success("Freesound API key saved");
                  } catch (e) { toast.error(`Save failed: ${e}`); }
                }}>Save</Button>
              </div>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Appearance */}
      <Card>
        <CardHeader>
          <CardTitle>Appearance</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm font-medium">Dark Mode</p>
              <p className="text-xs text-muted-foreground">Toggle between dark and light themes</p>
            </div>
            <Switch
              checked={theme === "dark"}
              onCheckedChange={toggleTheme}
            />
          </div>
          <Separator />
          <div>
            <p className="text-sm font-medium">Theme</p>
            <p className="text-xs text-muted-foreground mb-2">Choose a visual style for the app</p>
            <div className="flex flex-wrap gap-1.5">
              {[
                { id: "", label: "Default" },
                { id: "phantom", label: "Phantom Dark" },
                { id: "neon", label: "Neon Edge" },
                { id: "carbon", label: "Carbon Pro" },
                { id: "arctic", label: "Arctic Clean" },
                { id: "warm", label: "Warm Command" },
              ].map(t => (
                <Button key={t.id} variant="outline" size="sm" className="text-xs" onClick={async () => {
                  if (t.id) {
                    document.documentElement.setAttribute("data-theme", t.id);
                  } else {
                    document.documentElement.removeAttribute("data-theme");
                  }
                  try {
                    await invoke("set_preference", { key: "theme_variant", value: t.id });
                    toast.success(`Theme: ${t.label}`);
                  } catch {}
                }}>{t.label}</Button>
              ))}
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Discord Integration */}
      <Card>
        <CardHeader>
          <CardTitle>Discord Integration</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="space-y-2">
            <p className="text-sm font-medium">Webhook URL</p>
            <p className="text-xs text-muted-foreground">
              Paste a Discord webhook URL to share optimization profiles directly to a channel.
              Create one in Discord via Server Settings &gt; Integrations &gt; Webhooks.
            </p>
            <input
              type="text"
              value={discordWebhookUrl}
              onChange={(e) => setDiscordWebhookUrl(e.target.value)}
              placeholder="https://discord.com/api/webhooks/..."
              className="w-full h-8 rounded-lg border border-border bg-background px-3 text-sm placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-ring"
            />
            <div className="flex gap-2">
              <Button
                variant="secondary"
                size="sm"
                onClick={saveDiscordWebhook}
                disabled={discordSaving}
              >
                {discordSaving ? "Saving..." : "Save"}
              </Button>
              <Button
                variant="secondary"
                size="sm"
                onClick={testDiscordWebhook}
                disabled={discordTesting || !discordWebhookUrl.trim()}
              >
                {discordTesting ? "Testing..." : "Test"}
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Privacy */}
      <Card>
        <CardHeader>
          <CardTitle>Privacy</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm font-medium">Process Scanning</p>
              <p className="text-xs text-muted-foreground">Scan running processes to detect games and resource hogs</p>
            </div>
            <Switch
              checked={privacyProcessScanning}
              onCheckedChange={(v) => setPrivacyPref("privacy_process_scanning", v, setPrivacyProcessScanning)}
            />
          </div>
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm font-medium">Session Tracking</p>
              <p className="text-xs text-muted-foreground">Record play sessions with telemetry data for performance insights</p>
            </div>
            <Switch
              checked={privacySessionTracking}
              onCheckedChange={(v) => setPrivacyPref("privacy_session_tracking", v, setPrivacySessionTracking)}
            />
          </div>
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm font-medium">Mod Analysis</p>
              <p className="text-xs text-muted-foreground">Analyze installed mods to generate performance recommendations</p>
            </div>
            <Switch
              checked={privacyModAnalysis}
              onCheckedChange={(v) => setPrivacyPref("privacy_mod_analysis", v, setPrivacyModAnalysis)}
            />
          </div>
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm font-medium">Screen Capture</p>
              <p className="text-xs text-muted-foreground">Enable vision-based analysis via periodic screen captures</p>
            </div>
            <Switch
              checked={privacyScreenCapture}
              onCheckedChange={(v) => setPrivacyPref("privacy_screen_capture", v, setPrivacyScreenCapture)}
            />
          </div>
        </CardContent>
      </Card>

      {/* Optimization History */}
      <Card>
        <CardHeader>
          <CardTitle>
            Optimization History
            {history.data && (
              <span className="text-muted-foreground font-normal ml-2">({history.data.length})</span>
            )}
          </CardTitle>
        </CardHeader>
        <CardContent>
          {history.data && history.data.length > 0 ? (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Date</TableHead>
                  <TableHead>Type</TableHead>
                  <TableHead>Description</TableHead>
                  <TableHead>File</TableHead>
                  <TableHead>Status</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {history.data.map((action) => (
                  <TableRow key={action.id}>
                    <TableCell className="whitespace-nowrap text-xs">
                      {formatDate(action.applied_at)}
                    </TableCell>
                    <TableCell className="text-xs">{action.action_type}</TableCell>
                    <TableCell className="text-xs max-w-[300px] truncate">
                      {action.description}
                    </TableCell>
                    <TableCell className="font-mono text-xs max-w-[200px] truncate">
                      {action.file_path
                        ? action.file_path.split("/").pop() ?? action.file_path
                        : "-"}
                    </TableCell>
                    <TableCell>
                      {action.status === "applied" ? (
                        <Badge variant="default" className="bg-green-600/20 text-green-400 text-xs">
                          Applied
                        </Badge>
                      ) : (
                        <Badge variant="secondary" className="text-xs">
                          Rolled back
                        </Badge>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : (
            <p className="text-sm text-muted-foreground">No optimization actions recorded yet</p>
          )}
        </CardContent>
      </Card>

      {/* Ignore Rules */}
      <Card>
        <CardHeader>
          <CardTitle>
            Ignore Rules
            {ignoreRules.data && (
              <span className="text-muted-foreground font-normal ml-2">({ignoreRules.data.length})</span>
            )}
          </CardTitle>
        </CardHeader>
        <CardContent>
          {ignoreRules.data && ignoreRules.data.length > 0 ? (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Type</TableHead>
                  <TableHead>Pattern</TableHead>
                  <TableHead>Reason</TableHead>
                  <TableHead>Created</TableHead>
                  <TableHead>Actions</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {ignoreRules.data.map((rule) => (
                  <TableRow key={rule.id}>
                    <TableCell>{rule.rule_type}</TableCell>
                    <TableCell className="font-mono text-xs">{rule.pattern}</TableCell>
                    <TableCell>{rule.reason ?? "-"}</TableCell>
                    <TableCell>{new Date(rule.created_at).toLocaleDateString()}</TableCell>
                    <TableCell>
                      <Button
                        variant="destructive"
                        size="xs"
                        onClick={() => removeRule(rule.id)}
                      >
                        Remove
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : (
            <p className="text-sm text-muted-foreground">No ignore rules configured</p>
          )}
        </CardContent>
      </Card>

      <Separator />

      {/* Data Management */}
      <Card>
        <CardHeader>
          <CardTitle>Data Management</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm font-medium">Export Data</p>
              <p className="text-xs text-muted-foreground">
                Download all your data as a JSON file
              </p>
            </div>
            <Button variant="secondary" onClick={exportData} disabled={exporting}>
              {exporting ? "Exporting..." : "Export Data"}
            </Button>
          </div>
          <Separator />
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm font-medium">Application Log</p>
              <p className="text-xs text-muted-foreground">
                Open the log file for debugging and error reporting
              </p>
            </div>
            <Button variant="outline" onClick={async () => {
              try {
                const path = await invoke<string>("get_log_path");
                toast.success(`Log file: ${path}`);
                await revealItemInDir(path).catch(() => {
                  navigator.clipboard?.writeText(path).catch(() => {});
                  toast.info("Log path copied to clipboard");
                });
              } catch {
                toast.error("Could not locate log file");
              }
            }}>
              Open Log Folder
            </Button>
          </div>
        </CardContent>
      </Card>

      {/* Danger Zone */}
      <Card className="border-destructive/30">
        <CardHeader>
          <CardTitle className="text-destructive">Danger Zone</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm font-medium">Delete All Data</p>
              <p className="text-xs text-muted-foreground">
                Permanently remove all sessions, recommendations, and preferences
              </p>
            </div>
            <Dialog>
              <DialogTrigger render={<Button variant="destructive" />}>
                Delete All Data
              </DialogTrigger>
              <DialogContent>
                <DialogHeader>
                  <DialogTitle>Confirm Deletion</DialogTitle>
                </DialogHeader>
                <p className="text-sm text-muted-foreground">
                  This will permanently delete all stored data including sessions, recommendations,
                  and preferences. This action cannot be undone.
                </p>
                <DialogFooter>
                  <DialogClose render={<Button variant="secondary" />}>Cancel</DialogClose>
                  <DialogClose render={<Button variant="destructive" onClick={deleteAllData} />}>
                    Delete Everything
                  </DialogClose>
                </DialogFooter>
              </DialogContent>
            </Dialog>
          </div>
        </CardContent>
      </Card>

      {/* About */}
      <Card>
        <CardHeader>
          <CardTitle>About</CardTitle>
        </CardHeader>
        <CardContent>
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
            <dt className="text-muted-foreground">Application</dt>
            <dd>GamePilot</dd>
            <dt className="text-muted-foreground">Version</dt>
            <dd>{appVersion}</dd>
            <dt className="text-muted-foreground">Runtime</dt>
            <dd>Tauri 2 + React 19</dd>
            <dt className="text-muted-foreground">Purpose</dt>
            <dd>
              Multi-game AI auto-clipper, multi-track clip editor, and PC performance hub.
              Detects and grades highlights locally with Whisper and Ollama, tracks sessions and hardware diagnostics, and integrates with League of Legends, Minecraft, RuneScape, Path of Exile, Escape from Tarkov, and Steam.
            </dd>
          </dl>
        </CardContent>
      </Card>
    </div>
  );
}
