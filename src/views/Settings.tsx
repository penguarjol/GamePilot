import { useState, useEffect, useCallback, useRef } from "react";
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
import { open as openDialog, save } from "@tauri-apps/plugin-dialog";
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
import type {
  IgnoreRule,
  OptimizationAction,
  VoiceEnrollmentStatus,
  CaptionColorMode,
} from "@/types";

interface GameSkillInfo {
  game_id: string;
  game_name: string;
  genre: string;
  version: number;
  path: string;
  content: string;
  history_count: number;
  feedback_since_evolution: number;
  updated_at: string;
}

interface ViralBenchmarkResult {
  game_id: string;
  source: string;
  median_duration_s: number;
  top_hooks: string[];
  hashtags: string[];
  trending_topics: string[];
  sample_count: number;
  fetched_at: string;
}

interface TelemetryStatus {
  active_collectors: string[];
  recent_events_count: number;
  league_live: boolean;
  cs2_gsi_installed: boolean;
  medal_installed?: boolean;
  medal_detected?: boolean;
  medal_enabled?: boolean;
  medal_clips_indexed?: number;
  medal_telemetry_enabled?: boolean;
  collectors?: {
    medal?: {
      installed?: boolean;
      detected?: boolean;
      clips_indexed?: number;
      enabled?: boolean;
    };
  };
}

interface BrandPreset {
  id: string;
  name: string;
  watermark_text: string;
  watermark_pos: string;
  caption_style: string;
  vertical_layout: string;
  normalize_lufs: boolean;
  auto_duck_music: boolean;
  discord_fit: boolean;
}

interface SpeakerProfile {
  speaker_id: string;
  name: string;
  color: string;
}

const DEFAULT_SPEAKER_PROFILES: SpeakerProfile[] = [
  { speaker_id: "speaker_0", name: "You", color: "#22d3ee" },
  { speaker_id: "speaker_1", name: "Squadmate 1", color: "#facc15" },
  { speaker_id: "speaker_2", name: "Squadmate 2", color: "#34d399" },
  { speaker_id: "speaker_3", name: "Squadmate 3", color: "#fb7185" },
];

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
  const [autoEvolveSkills, setAutoEvolveSkills] = useState<boolean>(true);
  const [autoStickersSfx, setAutoStickersSfx] = useState<boolean>(true);
  const [visionModel, setVisionModel] = useState<string>("");
  const [localStickersDir, setLocalStickersDir] = useState<string>("");
  const [localSfxDir, setLocalSfxDir] = useState<string>("");
  const [localMusicDir, setLocalMusicDir] = useState<string>("");
  const [gameSkills, setGameSkills] = useState<GameSkillInfo[]>([]);
  const [selectedGameSkillId, setSelectedGameSkillId] = useState<string>("");
  const [gameSkillDraft, setGameSkillDraft] = useState<string>("");
  const [newGameSkillInput, setNewGameSkillInput] = useState<string>("");
  const [generatingGameSkill, setGeneratingGameSkill] = useState<boolean>(false);
  const [savingGameSkill, setSavingGameSkill] = useState<boolean>(false);
  const [evolvingGameSkill, setEvolvingGameSkill] = useState<boolean>(false);
  const [revertingGameSkill, setRevertingGameSkill] = useState<boolean>(false);
  const [syncingViral, setSyncingViral] = useState<boolean>(false);
  const [lastViralPulse, setLastViralPulse] = useState<ViralBenchmarkResult | null>(null);
  const [brandPresets, setBrandPresets] = useState<BrandPreset[]>([]);
  const [speakerProfiles, setSpeakerProfiles] = useState<SpeakerProfile[]>(DEFAULT_SPEAKER_PROFILES);
  const [savingSpeakerId, setSavingSpeakerId] = useState<string | null>(null);
  const [voiceStatus, setVoiceStatus] = useState<VoiceEnrollmentStatus>({
    enrolled: false,
    sample_duration_s: null,
    updated_at: null,
    caption_color_mode: "simple",
    custom_glossary: "",
  });
  const [recordingVoice, setRecordingVoice] = useState(false);
  const [recordingSecondsLeft, setRecordingSecondsLeft] = useState(10);
  const [enrollingVoice, setEnrollingVoice] = useState(false);
  const [clearingVoice, setClearingVoice] = useState(false);
  const [savingGlossary, setSavingGlossary] = useState(false);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const recordTimerRef = useRef<number | null>(null);
  const recordStartMsRef = useRef<number>(0);
  const [presetName, setPresetName] = useState<string>("");
  const [presetWatermark, setPresetWatermark] = useState<string>("");
  const [presetWatermarkPos, setPresetWatermarkPos] = useState<string>("bottom_right");
  const [presetCaptionStyle, setPresetCaptionStyle] = useState<string>("bold_yellow");
  const [presetVerticalLayout, setPresetVerticalLayout] = useState<string>("blur_canvas");
  const [presetNormalizeLufs, setPresetNormalizeLufs] = useState<boolean>(true);
  const [presetAutoDuck, setPresetAutoDuck] = useState<boolean>(true);
  const [presetDiscordFit, setPresetDiscordFit] = useState<boolean>(false);
  const [savingPreset, setSavingPreset] = useState<boolean>(false);
  const [telemetryStatus, setTelemetryStatus] = useState<TelemetryStatus | null>(null);
  const [medalTelemetryEnabled, setMedalTelemetryEnabled] = useState<boolean>(true);
  const [generatingCs2Gsi, setGeneratingCs2Gsi] = useState<boolean>(false);
  const [postizUrl, setPostizUrl] = useState("https://api.postiz.com");
  const [postizApiKey, setPostizApiKey] = useState("");
  const [giphyApiKey, setGiphyApiKey] = useState("");
  const [scrapebadgerApiKey, setScrapebadgerApiKey] = useState("");
  const [freesoundApiKey, setFreesoundApiKey] = useState("");
  const [aiMode, setAiMode] = useState<"local" | "gemini" | "hybrid">("local");
  const [aiLocalModel, setAiLocalModel] = useState("qwen3.5:9b");
  const [aiGeminiModel, setAiGeminiModel] = useState("gemini-helium");
  const [aiGeminiKey, setAiGeminiKey] = useState("");
  const [whopApiKey, setWhopApiKey] = useState("");
  const [aiBusy, setAiBusy] = useState<"save" | "detect" | "test" | null>(null);
  const [aiDetectNote, setAiDetectNote] = useState<string | null>(null);
  const [aiTestNote, setAiTestNote] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    invoke<Record<string, unknown>>("get_ai_provider_settings")
      .then((s) => {
        const mode = String(s.mode ?? s.ai_provider ?? "");
        if (mode === "local" || mode === "gemini" || mode === "hybrid") setAiMode(mode);
        if (typeof s.local_model === "string" && s.local_model) setAiLocalModel(s.local_model);
        if (typeof s.gemini_model === "string" && s.gemini_model) setAiGeminiModel(s.gemini_model);
        if (typeof s.gemini_api_key === "string") setAiGeminiKey(s.gemini_api_key);
        if (typeof s.whop_api_key === "string") setWhopApiKey(s.whop_api_key);
      })
      .catch(() => { /* backend command unavailable (browser preview) */ });
  }, []);

  const saveAiProvider = async (extra?: Record<string, unknown>) => {
    setAiBusy("save");
    try {
      await invoke("save_ai_provider_settings", {
        settings: {
          mode: aiMode,
          local_model: aiLocalModel,
          gemini_model: aiGeminiModel,
          gemini_api_key: aiGeminiKey.trim(),
          ...extra,
        },
      });
      toast.success("AI provider settings saved");
    } catch (e) {
      toast.error(`Could not save AI provider settings: ${e}`);
    } finally {
      setAiBusy(null);
    }
  };

  const detectBestLocalModel = async () => {
    setAiBusy("detect");
    setAiDetectNote(null);
    try {
      const res = await invoke<Record<string, unknown>>("detect_best_local_model");
      const rec = String(res.recommended ?? res.model ?? res.recommended_model ?? "").trim();
      const reason = typeof res.reason === "string" ? res.reason : "";
      const installed = Array.isArray(res.installed) ? res.installed.map(String) : [];
      if (rec) setAiLocalModel(rec);
      setAiDetectNote(
        rec
          ? `Recommended: ${rec}${reason ? ` — ${reason}` : ""}${installed.length ? ` (installed: ${installed.join(", ")})` : ""}`
          : "No suitable local model detected — pull qwen3.5:9b with Ollama.",
      );
    } catch (e) {
      setAiDetectNote(`Detection failed: ${e}`);
    } finally {
      setAiBusy(null);
    }
  };

  const testGeminiConnection = async () => {
    setAiBusy("test");
    setAiTestNote(null);
    try {
      const res = await invoke<unknown>("test_gemini_connection", {
        apiKey: aiGeminiKey.trim() || null,
        model: aiGeminiModel,
      });
      const r = res && typeof res === "object" ? (res as Record<string, unknown>) : {};
      const ok = r.ok !== false;
      const text = typeof res === "string" ? res : typeof r.message === "string" ? r.message : ok ? `Gemini ${aiGeminiModel} reachable` : "Gemini test failed";
      setAiTestNote({ ok, text });
      if (ok) toast.success(text);
      else toast.error(text);
    } catch (e) {
      setAiTestNote({ ok: false, text: String(e) });
      toast.error(`Gemini connection failed: ${e}`);
    } finally {
      setAiBusy(null);
    }
  };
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

  const loadGameSkills = useCallback(async (preferredGameId?: string) => {
    try {
      const list = await invoke<GameSkillInfo[]>("list_game_skills");
      setGameSkills(list);
      setSelectedGameSkillId(prev => {
        const target = preferredGameId || prev;
        const found = list.find(s => s.game_id === target) || list[0];
        if (found) {
          setGameSkillDraft(found.content);
          return found.game_id;
        }
        setGameSkillDraft("");
        return "";
      });
    } catch { /* ignore */ }
  }, []);

  const loadBrandPresets = useCallback(async () => {
    try {
      const list = await invoke<BrandPreset[]>("list_brand_presets");
      setBrandPresets(list);
    } catch { /* ignore */ }
  }, []);

  const loadSpeakerProfiles = useCallback(async () => {
    try {
      const list = await invoke<SpeakerProfile[]>("list_speaker_profiles");
      if (Array.isArray(list) && list.length > 0) {
        setSpeakerProfiles(list);
      }
    } catch { /* fallback to defaults */ }
  }, []);

  const loadVoiceEnrollment = useCallback(async () => {
    let loadedFromBackend = false;
    try {
      const st = await invoke<VoiceEnrollmentStatus>("get_voice_enrollment_status");
      if (st && typeof st.enrolled === "boolean") {
        setVoiceStatus({
          enrolled: st.enrolled,
          sample_duration_s: st.sample_duration_s ?? null,
          updated_at: st.updated_at ?? null,
          caption_color_mode: st.caption_color_mode === "squad" ? "squad" : "simple",
          custom_glossary: typeof st.custom_glossary === "string" ? st.custom_glossary : "",
        });
        loadedFromBackend = true;
      }
    } catch {
      /* backend command optional fallback below */
    }
    try {
      const [modePref, glossaryPref] = await Promise.all([
        invoke<string | null>("get_preference", { key: "caption_color_mode" }).catch(() => null),
        invoke<string | null>("get_preference", { key: "custom_glossary" }).catch(() => null),
      ]);
      setVoiceStatus((prev) => ({
        ...prev,
        caption_color_mode:
          modePref === "squad" || modePref === "simple"
            ? modePref
            : loadedFromBackend
              ? prev.caption_color_mode
              : "simple",
        custom_glossary:
          typeof glossaryPref === "string" && glossaryPref.length > 0
            ? glossaryPref
            : prev.custom_glossary,
      }));
    } catch {
      /* non-fatal */
    }
  }, []);

  useEffect(() => {
    return () => {
      if (recordTimerRef.current !== null) {
        window.clearInterval(recordTimerRef.current);
      }
      if (mediaRecorderRef.current && mediaRecorderRef.current.state !== "inactive") {
        mediaRecorderRef.current.stop();
      }
      mediaStreamRef.current?.getTracks().forEach((t) => t.stop());
    };
  }, []);

  const loadTelemetryStatus = useCallback(async () => {
    try {
      const [st, medalPref] = await Promise.all([
        invoke<TelemetryStatus>("get_telemetry_status").catch(() => null),
        invoke<string | null>("get_preference", { key: "medal_telemetry_enabled" }).catch(() => null),
      ]);
      if (st) {
        setTelemetryStatus(st);
      }
      if (medalPref !== null) {
        setMedalTelemetryEnabled(medalPref !== "false");
      } else {
        const backendMedalEnabled =
          st?.medal_telemetry_enabled ?? st?.medal_enabled ?? st?.collectors?.medal?.enabled;
        if (typeof backendMedalEnabled === "boolean") {
          setMedalTelemetryEnabled(backendMedalEnabled);
        }
      }
    } catch { /* ignore */ }
  }, []);

  const handleToggleMedalTelemetry = async (checked: boolean) => {
    setMedalTelemetryEnabled(checked);
    try {
      await invoke("set_preference", {
        key: "medal_telemetry_enabled",
        value: checked ? "true" : "false",
      });
      toast.success(
        checked
          ? "Medal Bookmarks & APM telemetry enabled"
          : "Medal Bookmarks & APM telemetry disabled"
      );
      await loadTelemetryStatus();
    } catch (err) {
      setMedalTelemetryEnabled(!checked);
      toast.error(`Failed to save Medal telemetry setting: ${err}`);
    }
  };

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
      if (typeof cfg.auto_evolve_skills === "boolean") setAutoEvolveSkills(cfg.auto_evolve_skills);
      if (typeof cfg.auto_stickers_sfx === "boolean") setAutoStickersSfx(cfg.auto_stickers_sfx);
      if (typeof cfg.vision_model === "string") setVisionModel(cfg.vision_model);
      if (typeof cfg.local_stickers_dir === "string") setLocalStickersDir(cfg.local_stickers_dir);
      if (typeof cfg.local_sfx_dir === "string") setLocalSfxDir(cfg.local_sfx_dir);
      if (typeof cfg.local_music_dir === "string") setLocalMusicDir(cfg.local_music_dir);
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
    loadGameSkills();
    loadBrandPresets();
    loadSpeakerProfiles();
    loadVoiceEnrollment();
    loadTelemetryStatus();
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

  const selectedGameSkill = gameSkills.find(s => s.game_id === selectedGameSkillId) ?? null;

  const browseLocalAssetFolder = async (
    configKey: "local_stickers_dir" | "local_sfx_dir" | "local_music_dir",
    label: string,
    setter: (v: string) => void
  ) => {
    try {
      const folder = await openDialog({ directory: true });
      if (typeof folder === "string" && folder.trim()) {
        const cleaned = folder.trim();
        setter(cleaned);
        await invoke("set_clipper_config", { key: configKey, value: cleaned });
        toast.success(`${label} folder saved`);
      }
    } catch (e) {
      toast.error(`Failed to pick ${label} folder: ${e}`);
    }
  };

  const handleGenerateGameSkill = async () => {
    const raw = newGameSkillInput.trim();
    if (!raw || generatingGameSkill) return;
    const gameId = raw.toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "");
    if (!gameId) return;
    setGeneratingGameSkill(true);
    try {
      const created = await invoke<GameSkillInfo>("generate_game_skill", {
        gameId,
        gameName: raw,
      });
      setNewGameSkillInput("");
      await loadGameSkills(created.game_id);
      setGameSkillDraft(created.content);
      setSelectedGameSkillId(created.game_id);
      toast.success(`Generated Game Skill for ${created.game_name} (v${created.version})`);
    } catch (e) {
      toast.error(`Generate Game Skill failed: ${e}`);
    } finally {
      setGeneratingGameSkill(false);
    }
  };

  const handleSaveGameSkill = async () => {
    if (!selectedGameSkillId || savingGameSkill) return;
    setSavingGameSkill(true);
    try {
      const updated = await invoke<GameSkillInfo>("save_game_skill", {
        gameId: selectedGameSkillId,
        content: gameSkillDraft,
      });
      await loadGameSkills(updated.game_id);
      toast.success(`Saved ${updated.game_name} Game Skill (v${updated.version})`);
    } catch (e) {
      toast.error(`Save Game Skill failed: ${e}`);
    } finally {
      setSavingGameSkill(false);
    }
  };

  const handleEvolveGameSkill = async () => {
    if (!selectedGameSkillId || evolvingGameSkill) return;
    setEvolvingGameSkill(true);
    try {
      const res = await invoke<{ skill: GameSkillInfo; changes_summary: string }>("evolve_game_skill", {
        gameId: selectedGameSkillId,
      });
      await loadGameSkills(res.skill.game_id);
      setGameSkillDraft(res.skill.content);
      toast.success(
        `Evolved ${res.skill.game_name} to v${res.skill.version}${res.changes_summary ? ` — ${res.changes_summary}` : ""}`
      );
    } catch (e) {
      toast.error(`Skill evolution failed: ${e}`);
    } finally {
      setEvolvingGameSkill(false);
    }
  };

  const handleRevertGameSkill = async () => {
    if (!selectedGameSkillId || revertingGameSkill) return;
    setRevertingGameSkill(true);
    try {
      const reverted = await invoke<GameSkillInfo>("revert_game_skill", {
        gameId: selectedGameSkillId,
      });
      await loadGameSkills(reverted.game_id);
      setGameSkillDraft(reverted.content);
      toast.success(`Reverted ${reverted.game_name} Game Skill to v${reverted.version}`);
    } catch (e) {
      toast.error(`Revert failed: ${e}`);
    } finally {
      setRevertingGameSkill(false);
    }
  };

  const handleSyncViralPulse = async () => {
    if (!selectedGameSkillId || syncingViral) return;
    setSyncingViral(true);
    try {
      const res = await invoke<ViralBenchmarkResult>("sync_game_viral_benchmarks", {
        gameId: selectedGameSkillId,
        force: true,
      });
      setLastViralPulse(res);
      await loadGameSkills(selectedGameSkillId);
      const topTags = (res.hashtags ?? []).slice(0, 5).join(" ");
      toast.success(
        `Viral pulse synced (${res.source})${topTags ? `: ${topTags}` : ""}`
      );
    } catch (e) {
      toast.error(`Viral pulse sync failed: ${e}`);
    } finally {
      setSyncingViral(false);
    }
  };

  const handleSaveBrandPreset = async () => {
    const trimmedName = presetName.trim();
    if (!trimmedName || savingPreset) return;
    setSavingPreset(true);
    try {
      const idSlug = trimmedName.toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "") || crypto.randomUUID();
      const preset: BrandPreset = {
        id: idSlug,
        name: trimmedName,
        watermark_text: presetWatermark.trim(),
        watermark_pos: presetWatermarkPos,
        caption_style: presetCaptionStyle,
        vertical_layout: presetVerticalLayout,
        normalize_lufs: presetNormalizeLufs,
        auto_duck_music: presetAutoDuck,
        discord_fit: presetDiscordFit,
      };
      await invoke<BrandPreset>("save_brand_preset", { preset });
      setPresetName("");
      setPresetWatermark("");
      await loadBrandPresets();
      toast.success(`Saved brand preset "${trimmedName}"`);
    } catch (e) {
      toast.error(`Save brand preset failed: ${e}`);
    } finally {
      setSavingPreset(false);
    }
  };

  const handleDeleteBrandPreset = async (id: string, name: string) => {
    try {
      await invoke("delete_brand_preset", { id });
      await loadBrandPresets();
      toast.success(`Deleted brand preset "${name}"`);
    } catch (e) {
      toast.error(`Delete failed: ${e}`);
    }
  };

  const updateSpeakerField = (speakerId: string, patch: Partial<SpeakerProfile>) => {
    setSpeakerProfiles(prev =>
      prev.map(p => (p.speaker_id === speakerId ? { ...p, ...patch } : p))
    );
  };

  const handleSaveSpeakerProfile = async (profile: SpeakerProfile) => {
    if (savingSpeakerId) return;
    setSavingSpeakerId(profile.speaker_id);
    const cleanedName = profile.name.trim() || profile.speaker_id;
    try {
      const saved = await invoke<SpeakerProfile>("save_speaker_profile", {
        speakerId: profile.speaker_id,
        name: cleanedName,
        color: profile.color,
      });
      setSpeakerProfiles(prev =>
        prev.map(p => (p.speaker_id === profile.speaker_id ? saved : p))
      );
      toast.success(`Saved voice profile "${saved.name}"`);
    } catch (e) {
      toast.error(`Save voice profile failed: ${e}`);
    } finally {
      setSavingSpeakerId(null);
    }
  };

  const handleDeleteSpeakerProfile = async (speakerId: string, name: string) => {
    try {
      await invoke("delete_speaker_profile", { speakerId });
      setSpeakerProfiles(prev => prev.filter(p => p.speaker_id !== speakerId));
      toast.success(`Deleted voice profile "${name}"`);
    } catch (e) {
      toast.error(`Delete voice profile failed: ${e}`);
    }
  };

  const handleAddSpeakerProfile = async () => {
    const nextIdx = speakerProfiles.length;
    const palette = ["#22d3ee", "#facc15", "#34d399", "#fb7185", "#a78bfa", "#fb923c"];
    const nextId = `speaker_${nextIdx}`;
    const nextProfile: SpeakerProfile = {
      speaker_id: nextId,
      name: `Squadmate ${nextIdx}`,
      color: palette[nextIdx % palette.length],
    };
    setSpeakerProfiles(prev => [...prev, nextProfile]);
    try {
      await invoke<SpeakerProfile>("save_speaker_profile", {
        speakerId: nextProfile.speaker_id,
        name: nextProfile.name,
        color: nextProfile.color,
      });
      toast.success(`Added voice profile "${nextProfile.name}"`);
    } catch {
      /* keep local draft so user can edit and save */
    }
  };

  const handleGenerateCs2Gsi = async () => {
    if (generatingCs2Gsi) return;
    setGeneratingCs2Gsi(true);
    try {
      const res = await invoke<{ path: string; port: number }>("generate_cs2_gsi_config");
      toast.success(`CS2 GSI config written to ${res.path} (port ${res.port})`);
      await loadTelemetryStatus();
    } catch (e) {
      toast.error(`CS2 GSI config failed: ${e}`);
    } finally {
      setGeneratingCs2Gsi(false);
    }
  };

  const stopVoiceRecordingCleanup = () => {
    if (recordTimerRef.current !== null) {
      window.clearInterval(recordTimerRef.current);
      recordTimerRef.current = null;
    }
    mediaStreamRef.current?.getTracks().forEach((t) => t.stop());
    mediaStreamRef.current = null;
    mediaRecorderRef.current = null;
    setRecordingVoice(false);
    setRecordingSecondsLeft(10);
  };

  const handleRecordVoiceSample = async () => {
    if (enrollingVoice) return;
    if (recordingVoice && mediaRecorderRef.current) {
      if (mediaRecorderRef.current.state !== "inactive") {
        mediaRecorderRef.current.stop();
      }
      return;
    }

    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
      toast.error("Microphone recording is unavailable in this environment. Use Enroll From Clip/Audio File instead.");
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      mediaStreamRef.current = stream;
      const chunks: BlobPart[] = [];
      const recorder = new MediaRecorder(stream);
      mediaRecorderRef.current = recorder;
      recordStartMsRef.current = Date.now();

      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) chunks.push(ev.data);
      };

      recorder.onstop = async () => {
        const durationS = Math.max(1, Math.round(((Date.now() - recordStartMsRef.current) / 1000) * 10) / 10);
        const mimeType = recorder.mimeType || "audio/webm";
        const blob = new Blob(chunks, { type: mimeType });
        stopVoiceRecordingCleanup();
        setEnrollingVoice(true);
        try {
          const base64 = await new Promise<string>((resolve, reject) => {
            const reader = new FileReader();
            reader.onloadend = () => {
              const result = typeof reader.result === "string" ? reader.result : "";
              const commaIdx = result.indexOf(",");
              resolve(commaIdx >= 0 ? result.slice(commaIdx + 1) : result);
            };
            reader.onerror = () => reject(new Error("Failed to read recorded audio"));
            reader.readAsDataURL(blob);
          });
          const res = await invoke<Partial<VoiceEnrollmentStatus>>("enroll_user_voice", {
            audioBase64: base64,
            mimeType,
            durationS,
          });
          setVoiceStatus((prev) => ({
            ...prev,
            enrolled: true,
            sample_duration_s: res?.sample_duration_s ?? durationS,
            updated_at: res?.updated_at ?? new Date().toISOString(),
          }));
          toast.success(`Voiceprint enrolled (${(res?.sample_duration_s ?? durationS).toFixed(1)}s sample)`);
        } catch (e) {
          toast.error(`Voice enrollment failed: ${e}`);
        } finally {
          setEnrollingVoice(false);
        }
      };

      setRecordingVoice(true);
      setRecordingSecondsLeft(10);
      recorder.start();
      toast.info("Speak naturally for up to 10 seconds to enroll your voiceprint...");

      recordTimerRef.current = window.setInterval(() => {
        setRecordingSecondsLeft((sec) => {
          if (sec <= 1) {
            if (mediaRecorderRef.current && mediaRecorderRef.current.state !== "inactive") {
              mediaRecorderRef.current.stop();
            }
            return 0;
          }
          return sec - 1;
        });
      }, 1000);
    } catch (e) {
      stopVoiceRecordingCleanup();
      toast.error(`Could not access microphone: ${e}`);
    }
  };

  const handleEnrollVoiceFromFile = async () => {
    if (enrollingVoice || recordingVoice) return;
    try {
      const picked = await openDialog({
        multiple: false,
        filters: [
          {
            name: "Audio or Video",
            extensions: ["wav", "mp3", "m4a", "ogg", "flac", "mp4", "mkv", "mov"],
          },
        ],
      });
      if (typeof picked !== "string" || !picked.trim()) return;
      setEnrollingVoice(true);
      const res = await invoke<Partial<VoiceEnrollmentStatus>>("enroll_user_voice", {
        filePath: picked.trim(),
      });
      setVoiceStatus((prev) => ({
        ...prev,
        enrolled: true,
        sample_duration_s: res?.sample_duration_s ?? prev.sample_duration_s,
        updated_at: res?.updated_at ?? new Date().toISOString(),
      }));
      toast.success("Voiceprint enrolled from selected media file");
    } catch (e) {
      toast.error(`File enrollment failed: ${e}`);
    } finally {
      setEnrollingVoice(false);
    }
  };

  const handleClearVoiceprint = async () => {
    if (clearingVoice) return;
    setClearingVoice(true);
    try {
      await invoke("clear_user_voice").catch(() => invoke("delete_user_voice"));
      setVoiceStatus((prev) => ({
        ...prev,
        enrolled: false,
        sample_duration_s: null,
        updated_at: null,
      }));
      toast.success("Voiceprint cleared");
    } catch (e) {
      toast.error(`Clear voiceprint failed: ${e}`);
    } finally {
      setClearingVoice(false);
    }
  };

  const handleCaptionColorModeChange = async (mode: CaptionColorMode) => {
    setVoiceStatus((prev) => ({ ...prev, caption_color_mode: mode }));
    try {
      await invoke("set_preference", { key: "caption_color_mode", value: mode });
      invoke("set_clipper_config", { key: "caption_color_mode", value: mode }).catch(() => {});
      toast.success(
        mode === "simple"
          ? "Caption color mode: Simple 2-Color (Me = Cyan, Others = Amber)"
          : "Caption color mode: Squad Colors (Per Teammate)"
      );
    } catch (e) {
      toast.error(`Failed to save caption mode: ${e}`);
    }
  };

  const handleSaveCustomGlossary = async (silent = false) => {
    if (savingGlossary) return;
    setSavingGlossary(true);
    const cleaned = voiceStatus.custom_glossary.trim();
    try {
      await invoke("set_preference", { key: "custom_glossary", value: cleaned });
      invoke("set_clipper_config", { key: "custom_glossary", value: cleaned }).catch(() => {});
      if (!silent) {
        toast.success("Custom gaming glossary saved for Whisper & Qwen3");
      }
    } catch (e) {
      if (!silent) toast.error(`Save glossary failed: ${e}`);
    } finally {
      setSavingGlossary(false);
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

            <div className="flex items-center justify-between gap-4">
              <div>
                <p className="text-sm font-medium">Auto-Evolve Game Skills from Review Feedback</p>
                <p className="text-xs text-muted-foreground">
                  Automatically refine each game&apos;s skill weights and rubric via local Qwen3 after every 5 graded clips (with full version history and 1-click revert).
                </p>
              </div>
              <Switch
                aria-label="Auto-Evolve Game Skills"
                checked={autoEvolveSkills}
                onCheckedChange={async (checked) => {
                  setAutoEvolveSkills(checked);
                  try {
                    await invoke("set_clipper_config", { key: "auto_evolve_skills", value: String(checked) });
                    toast.success(`Auto-evolve game skills ${checked ? "enabled" : "disabled"}`);
                  } catch {}
                }}
              />
            </div>

            <div className="flex items-center justify-between gap-4">
              <div>
                <p className="text-sm font-medium">AI Auto-Stickers &amp; SFX in Pre-Rendered Edits</p>
                <p className="text-xs text-muted-foreground">
                  Let Qwen3 automatically place a timed reaction overlay (native meme badge or local/GIPHY sticker) and built-in SFX cue at the clip peak.
                </p>
              </div>
              <Switch
                aria-label="AI Auto-Stickers and SFX"
                checked={autoStickersSfx}
                onCheckedChange={async (checked) => {
                  setAutoStickersSfx(checked);
                  try {
                    await invoke("set_clipper_config", { key: "auto_stickers_sfx", value: String(checked) });
                    toast.success(`AI Auto-Stickers & SFX ${checked ? "enabled" : "disabled"}`);
                  } catch {}
                }}
              />
            </div>

            <div className="space-y-1.5 pt-1">
              <p className="text-sm font-medium">Local Vision Model (Optional Keyframe Check)</p>
              <p className="text-xs text-muted-foreground">
                Optional local Ollama vision model (e.g. qwen2.5vl:7b) to inspect 3 keyframes per clip and catch muted gameplay vs death/lobby screens. Leave blank for auto-detect or text-only scoring.
              </p>
              <div className="flex gap-2">
                <input
                  type="text"
                  aria-label="Ollama Vision Model"
                  className="flex-1 text-sm bg-muted border border-border rounded px-3 py-1.5"
                  placeholder="e.g. qwen2.5vl:7b (blank = auto-detect / text-only)"
                  value={visionModel}
                  onChange={e => setVisionModel(e.target.value)}
                  onBlur={async () => {
                    try {
                      await invoke("set_clipper_config", { key: "vision_model", value: visionModel.trim() });
                    } catch {}
                  }}
                />
                <Button
                  variant="outline"
                  size="sm"
                  onClick={async () => {
                    try {
                      await invoke("set_clipper_config", { key: "vision_model", value: visionModel.trim() });
                      toast.success(
                        visionModel.trim()
                          ? `Vision model set to ${visionModel.trim()}`
                          : "Vision model set to auto-detect / text-only"
                      );
                    } catch (e) {
                      toast.error(`Save failed: ${e}`);
                    }
                  }}
                >
                  Save Vision Model
                </Button>
              </div>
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
              <div className="flex gap-2">
                <input
                  type="password"
                  aria-label="Whop Content Rewards API key"
                  data-testid="settings-whop-api-key"
                  className="flex-1 text-sm bg-muted border border-border rounded px-3 py-1.5"
                  placeholder="Whop Content Rewards API key (whop.com/dashboard/developer)"
                  value={whopApiKey}
                  onChange={e => setWhopApiKey(e.target.value)}
                  onBlur={async () => { try { await invoke("save_ai_provider_settings", { settings: { whop_api_key: whopApiKey.trim() } }); } catch {} }}
                />
                <Button variant="outline" size="sm" onClick={async () => {
                  try {
                    await invoke("save_ai_provider_settings", { settings: { whop_api_key: whopApiKey.trim() } });
                    toast.success("Whop API key saved");
                  } catch (e) { toast.error(`Save failed: ${e}`); }
                }}>Save</Button>
              </div>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* AI Brain Provider & Gemini Integration */}
      <Card data-testid="ai-provider-settings-card" className="bg-card/90 border-border/70 shadow-sm">
        <CardHeader className="flex flex-row items-center justify-between space-y-0">
          <CardTitle>AI Brain Provider &amp; Gemini Integration</CardTitle>
          <Badge variant="secondary" className="text-[11px]">
            {aiMode === "local" ? `Local ${aiLocalModel}` : aiMode === "gemini" ? `Gemini ${aiGeminiModel}` : "Hybrid"}
          </Badge>
        </CardHeader>
        <CardContent className="space-y-4">
          <div>
            <p className="text-sm font-medium">Provider Mode</p>
            <p className="text-xs text-muted-foreground mb-2">
              Choose where highlight scoring runs. Local keeps everything on your GPU; Gemini uses your subscription or API key; Hybrid scores locally and reranks the top clips with Gemini.
            </p>
            <div role="radiogroup" aria-label="AI provider mode" className="inline-flex flex-wrap rounded-lg border border-border bg-muted/50 p-0.5 gap-0.5">
              {([
                { id: "local", label: "Local Ollama" },
                { id: "gemini", label: "Gemini Subscription / API" },
                { id: "hybrid", label: "Hybrid (Local + Gemini Rerank)" },
              ] as const).map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  role="radio"
                  aria-checked={aiMode === opt.id}
                  data-testid={`ai-mode-${opt.id}`}
                  onClick={() => setAiMode(opt.id)}
                  className={`px-3 py-1.5 text-xs font-medium rounded-md transition-colors cursor-pointer ${
                    aiMode === opt.id ? "bg-primary text-primary-foreground shadow-sm" : "text-muted-foreground hover:text-foreground"
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>

          {aiMode !== "gemini" && (
            <div className="space-y-2 rounded-xl border border-border/70 bg-background/60 p-3.5">
              <p className="text-sm font-medium">Local Model</p>
              <div className="flex flex-wrap items-center gap-2">
                <select
                  aria-label="Local Ollama model"
                  data-testid="ai-local-model-select"
                  className="text-sm bg-muted border border-border rounded px-3 py-1.5"
                  value={aiLocalModel}
                  onChange={e => setAiLocalModel(e.target.value)}
                >
                  <option value="qwen3.5:9b">qwen3.5:9b (best for 12 GB GPUs)</option>
                  <option value="qwen3:8b">qwen3:8b (lighter / faster)</option>
                </select>
                <Button variant="outline" size="sm" data-testid="ai-detect-local-model" disabled={aiBusy !== null} onClick={detectBestLocalModel}>
                  {aiBusy === "detect" ? "Detecting..." : "Auto-Detect Best Local Model"}
                </Button>
              </div>
              {aiDetectNote && <p className="text-xs text-muted-foreground">{aiDetectNote}</p>}
            </div>
          )}

          {aiMode !== "local" && (
            <div className="space-y-2 rounded-xl border border-border/70 bg-background/60 p-3.5">
              <p className="text-sm font-medium">Gemini</p>
              <input
                type="password"
                aria-label="Gemini API key"
                data-testid="ai-gemini-api-key"
                className="w-full text-sm bg-muted border border-border rounded px-3 py-1.5"
                placeholder="Gemini API key (aistudio.google.com/apikey)"
                value={aiGeminiKey}
                onChange={e => setAiGeminiKey(e.target.value)}
              />
              <div className="grid grid-cols-1 md:grid-cols-3 gap-2">
                {([
                  { id: "gemini-helium", name: "Gemini Helium", note: "Fast Default" },
                  { id: "gemini-4-neon", name: "Gemini 4 Neon", note: "Frontier Multimodal" },
                  { id: "gemini-decision-2", name: "Gemini Decision 2", note: "Calibrated Scoring" },
                ] as const).map((m) => (
                  <button
                    key={m.id}
                    type="button"
                    data-testid={`ai-gemini-model-${m.id}`}
                    aria-pressed={aiGeminiModel === m.id}
                    onClick={() => setAiGeminiModel(m.id)}
                    className={`text-left rounded-lg border px-3 py-2 transition-colors cursor-pointer ${
                      aiGeminiModel === m.id ? "border-primary/60 bg-primary/10" : "border-border/70 hover:bg-muted/60"
                    }`}
                  >
                    <p className="text-sm font-medium">{m.name}</p>
                    <p className="text-[11px] text-muted-foreground">{m.note}</p>
                  </button>
                ))}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Button variant="outline" size="sm" data-testid="ai-test-gemini" disabled={aiBusy !== null} onClick={testGeminiConnection}>
                  {aiBusy === "test" ? "Testing..." : "Test Gemini Connection"}
                </Button>
                {aiTestNote && (
                  <span className={`text-xs ${aiTestNote.ok ? "text-emerald-300" : "text-rose-300"}`}>{aiTestNote.text}</span>
                )}
              </div>
            </div>
          )}

          <div className="flex justify-end">
            <Button size="sm" data-testid="ai-provider-save" disabled={aiBusy !== null} onClick={() => saveAiProvider()}>
              {aiBusy === "save" ? "Saving..." : "Save AI Provider"}
            </Button>
          </div>
        </CardContent>
      </Card>

      {/* Per-Game Skills (Auto-Generated & Self-Improving) */}
      <Card>
        <CardHeader>
          <CardTitle>Per-Game Skills (Auto-Generated &amp; Self-Improving)</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <p className="text-xs text-muted-foreground">
            Tailored YAML detection parameters and LLM scoring rubrics per game. Generated automatically on first encounter and continuously improved from your Review approvals and critiques.
          </p>

          <div className="flex gap-2 flex-wrap">
            <input
              type="text"
              aria-label="Generate Game Skill Input"
              className="flex-1 min-w-[200px] text-sm bg-muted border border-border rounded px-3 py-1.5"
              placeholder="Game name or id (e.g. league, pubg, tft, cs2)"
              value={newGameSkillInput}
              onChange={e => setNewGameSkillInput(e.target.value)}
            />
            <Button
              variant="outline"
              size="sm"
              disabled={generatingGameSkill || !newGameSkillInput.trim()}
              onClick={handleGenerateGameSkill}
            >
              {generatingGameSkill ? "Generating..." : "Generate Game Skill"}
            </Button>
          </div>

          {gameSkills.length > 0 ? (
            <div className="space-y-3">
              <div className="flex flex-wrap gap-1.5">
                {gameSkills.map(skill => {
                  const active = skill.game_id === selectedGameSkillId;
                  return (
                    <button
                      key={skill.game_id}
                      type="button"
                      onClick={() => {
                        setSelectedGameSkillId(skill.game_id);
                        setGameSkillDraft(skill.content);
                      }}
                      className={`flex items-center gap-1.5 rounded-md border px-2.5 py-1.5 text-xs transition-colors ${
                        active
                          ? "border-primary bg-primary/10 text-foreground"
                          : "border-border bg-muted/40 text-muted-foreground hover:bg-muted"
                      }`}
                    >
                      <Badge variant="outline" className="text-[10px]">{skill.game_id}</Badge>
                      <span className="font-medium text-foreground">{skill.game_name}</span>
                      {skill.genre && <Badge variant="secondary" className="text-[10px]">{skill.genre}</Badge>}
                      <Badge variant="default" className="text-[10px]">v{skill.version}</Badge>
                      {skill.history_count > 0 && (
                        <span className="text-[10px] text-muted-foreground">({skill.history_count} prev)</span>
                      )}
                    </button>
                  );
                })}
              </div>

              {selectedGameSkill && (
                <div className="space-y-2">
                  <div className="flex items-center justify-between text-xs text-muted-foreground flex-wrap gap-2">
                    <span>
                      Editing <strong className="text-foreground">{selectedGameSkill.game_name}</strong> · v{selectedGameSkill.version} · {selectedGameSkill.history_count} archived revision{selectedGameSkill.history_count !== 1 ? "s" : ""} · {selectedGameSkill.feedback_since_evolution} new review{selectedGameSkill.feedback_since_evolution !== 1 ? "s" : ""}
                    </span>
                    <span className="font-mono text-[11px] truncate max-w-[280px]">{selectedGameSkill.path}</span>
                  </div>
                  <textarea
                    aria-label="Game Skill Content"
                    className="w-full font-mono text-xs bg-muted border border-border rounded p-2.5 h-44 resize-y"
                    value={gameSkillDraft}
                    onChange={e => setGameSkillDraft(e.target.value)}
                  />
                  <div className="flex items-center gap-2 flex-wrap">
                    <Button
                      variant="outline"
                      size="sm"
                      className="text-xs"
                      disabled={savingGameSkill}
                      onClick={handleSaveGameSkill}
                    >
                      {savingGameSkill ? "Saving..." : "Save Game Skill"}
                    </Button>
                    <Button
                      variant="secondary"
                      size="sm"
                      className="text-xs"
                      disabled={evolvingGameSkill}
                      onClick={handleEvolveGameSkill}
                    >
                      {evolvingGameSkill ? "Evolving..." : "Evolve from Feedback"}
                    </Button>
                    {selectedGameSkill.history_count > 0 && (
                      <Button
                        variant="ghost"
                        size="sm"
                        className="text-xs"
                        disabled={revertingGameSkill}
                        onClick={handleRevertGameSkill}
                      >
                        {revertingGameSkill ? "Reverting..." : "Revert Version"}
                      </Button>
                    )}
                    <Button
                      variant="outline"
                      size="sm"
                      className="text-xs ml-auto"
                      disabled={syncingViral}
                      onClick={handleSyncViralPulse}
                    >
                      {syncingViral ? "Syncing..." : "Sync Viral Pulse"}
                    </Button>
                  </div>
                  {lastViralPulse && lastViralPulse.game_id.toLowerCase() === selectedGameSkill.game_id.toLowerCase() && (
                    <div className="rounded-md bg-muted/50 border border-border px-3 py-2 text-xs space-y-1">
                      <div className="flex items-center gap-2 flex-wrap">
                        <Badge variant="secondary" className="text-[10px]">Source: {lastViralPulse.source}</Badge>
                        <span className="text-muted-foreground">
                          Median length: {Math.round(lastViralPulse.median_duration_s)}s · {lastViralPulse.sample_count} samples
                        </span>
                      </div>
                      {lastViralPulse.hashtags.length > 0 && (
                        <div className="text-[11px] text-muted-foreground truncate">
                          Top hashtags: <span className="text-foreground">{lastViralPulse.hashtags.slice(0, 8).join(" ")}</span>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              )}
            </div>
          ) : (
            <p className="text-xs text-muted-foreground italic">
              No per-game skills generated yet. Process a game recording or enter a game name above to generate one now.
            </p>
          )}
        </CardContent>
      </Card>

      {/* Zero-Key Local Assets & Creator Brand Presets */}
      <Card>
        <CardHeader>
          <CardTitle>Zero-Key Local Assets &amp; Creator Brand Presets</CardTitle>
        </CardHeader>
        <CardContent className="space-y-5">
          <div className="space-y-3">
            <div>
              <p className="text-sm font-medium">Local Media Folders (No API Keys Required)</p>
              <p className="text-xs text-muted-foreground">
                Point GamePilot at local sticker/GIF, SFX, and background music folders to power native overlays and auto-ducked soundtracks completely offline.
              </p>
            </div>
            <div className="space-y-2">
              <div className="flex gap-2 items-center">
                <span className="text-xs text-muted-foreground w-28 shrink-0">Local Stickers</span>
                <input
                  type="text"
                  aria-label="Local Stickers Folder"
                  className="flex-1 text-xs font-mono bg-muted border border-border rounded px-2.5 py-1.5"
                  placeholder="Optional local stickers/GIFs folder"
                  value={localStickersDir}
                  onChange={e => setLocalStickersDir(e.target.value)}
                  onBlur={async () => { try { await invoke("set_clipper_config", { key: "local_stickers_dir", value: localStickersDir.trim() }); } catch {} }}
                />
                <Button
                  variant="outline"
                  size="sm"
                  className="text-xs"
                  onClick={() => browseLocalAssetFolder("local_stickers_dir", "Local Stickers", setLocalStickersDir)}
                >
                  Browse
                </Button>
              </div>
              <div className="flex gap-2 items-center">
                <span className="text-xs text-muted-foreground w-28 shrink-0">Local SFX</span>
                <input
                  type="text"
                  aria-label="Local SFX Folder"
                  className="flex-1 text-xs font-mono bg-muted border border-border rounded px-2.5 py-1.5"
                  placeholder="Optional local sound effects folder (.wav/.mp3)"
                  value={localSfxDir}
                  onChange={e => setLocalSfxDir(e.target.value)}
                  onBlur={async () => { try { await invoke("set_clipper_config", { key: "local_sfx_dir", value: localSfxDir.trim() }); } catch {} }}
                />
                <Button
                  variant="outline"
                  size="sm"
                  className="text-xs"
                  onClick={() => browseLocalAssetFolder("local_sfx_dir", "Local SFX", setLocalSfxDir)}
                >
                  Browse
                </Button>
              </div>
              <div className="flex gap-2 items-center">
                <span className="text-xs text-muted-foreground w-28 shrink-0">Local Music</span>
                <input
                  type="text"
                  aria-label="Local Music Folder"
                  className="flex-1 text-xs font-mono bg-muted border border-border rounded px-2.5 py-1.5"
                  placeholder="Optional background music folder for auto-ducking"
                  value={localMusicDir}
                  onChange={e => setLocalMusicDir(e.target.value)}
                  onBlur={async () => { try { await invoke("set_clipper_config", { key: "local_music_dir", value: localMusicDir.trim() }); } catch {} }}
                />
                <Button
                  variant="outline"
                  size="sm"
                  className="text-xs"
                  onClick={() => browseLocalAssetFolder("local_music_dir", "Local Music", setLocalMusicDir)}
                >
                  Browse
                </Button>
              </div>
            </div>
          </div>

          <Separator />

          <div className="space-y-3">
            <div>
              <p className="text-sm font-medium">Creator Brand Presets</p>
              <p className="text-xs text-muted-foreground">
                Save reusable style kits (watermark handle, 9:16 vertical layout, captions, -14 LUFS loudness, and Discord &lt;9.5 MB auto-fit).
              </p>
            </div>

            {brandPresets.length > 0 ? (
              <div className="space-y-1.5">
                {brandPresets.map(preset => (
                  <div key={preset.id} className="flex items-center justify-between gap-2 bg-muted/50 rounded px-3 py-2 text-xs flex-wrap">
                    <div className="flex items-center gap-2 flex-wrap min-w-0">
                      <span className="font-medium">{preset.name}</span>
                      {preset.watermark_text && (
                        <Badge variant="outline" className="text-[10px]">{preset.watermark_text}</Badge>
                      )}
                      <Badge variant="secondary" className="text-[10px]">{preset.vertical_layout}</Badge>
                      {preset.normalize_lufs && <Badge variant="secondary" className="text-[10px]">-14 LUFS</Badge>}
                      {preset.auto_duck_music && <Badge variant="secondary" className="text-[10px]">Auto-Duck</Badge>}
                      {preset.discord_fit && <Badge variant="secondary" className="text-[10px]">Discord Fit</Badge>}
                    </div>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="text-xs h-6 px-2 text-destructive"
                      onClick={() => handleDeleteBrandPreset(preset.id, preset.name)}
                    >
                      Delete
                    </Button>
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-xs text-muted-foreground italic">No brand presets saved yet.</p>
            )}

            <div className="rounded-md border border-border bg-muted/30 p-3 space-y-2.5">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                <input
                  type="text"
                  aria-label="Brand Preset Name"
                  className="text-xs bg-muted border border-border rounded px-2.5 py-1.5"
                  placeholder="Preset name (e.g. Main TikTok)"
                  value={presetName}
                  onChange={e => setPresetName(e.target.value)}
                />
                <input
                  type="text"
                  aria-label="Brand Watermark Text"
                  className="text-xs bg-muted border border-border rounded px-2.5 py-1.5"
                  placeholder="Watermark text (e.g. @yourhandle)"
                  value={presetWatermark}
                  onChange={e => setPresetWatermark(e.target.value)}
                />
              </div>
              <div className="flex items-center gap-2 flex-wrap">
                <select
                  aria-label="Brand Vertical Layout"
                  className="text-xs bg-muted border border-border rounded px-2 py-1.5"
                  value={presetVerticalLayout}
                  onChange={e => setPresetVerticalLayout(e.target.value)}
                >
                  <option value="center">9:16 Center Crop</option>
                  <option value="blur_canvas">9:16 Blur Canvas (Full HUD)</option>
                  <option value="split_focus">9:16 Split Focus</option>
                </select>
                <select
                  aria-label="Brand Watermark Position"
                  className="text-xs bg-muted border border-border rounded px-2 py-1.5"
                  value={presetWatermarkPos}
                  onChange={e => setPresetWatermarkPos(e.target.value)}
                >
                  <option value="bottom_right">Watermark: Bottom Right</option>
                  <option value="bottom_left">Watermark: Bottom Left</option>
                  <option value="top_right">Watermark: Top Right</option>
                  <option value="top_left">Watermark: Top Left</option>
                </select>
                <select
                  aria-label="Brand Caption Style"
                  className="text-xs bg-muted border border-border rounded px-2 py-1.5"
                  value={presetCaptionStyle}
                  onChange={e => setPresetCaptionStyle(e.target.value)}
                >
                  <option value="bold_yellow">Captions: Bold Yellow</option>
                  <option value="clean_white">Captions: Clean White</option>
                  <option value="neon_pop">Captions: Neon Pop</option>
                  <option value="minimal">Captions: Minimal</option>
                </select>
              </div>
              <div className="flex items-center justify-between gap-3 flex-wrap">
                <div className="flex items-center gap-4 flex-wrap text-xs">
                  <label className="flex items-center gap-1.5 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={presetNormalizeLufs}
                      onChange={e => setPresetNormalizeLufs(e.target.checked)}
                    />
                    <span>-14 LUFS Loudness</span>
                  </label>
                  <label className="flex items-center gap-1.5 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={presetAutoDuck}
                      onChange={e => setPresetAutoDuck(e.target.checked)}
                    />
                    <span>Auto-Duck Music</span>
                  </label>
                  <label className="flex items-center gap-1.5 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={presetDiscordFit}
                      onChange={e => setPresetDiscordFit(e.target.checked)}
                    />
                    <span>Discord Auto-Fit (&lt;9.5 MB)</span>
                  </label>
                </div>
                <Button
                  size="sm"
                  variant="outline"
                  className="text-xs"
                  disabled={savingPreset || !presetName.trim()}
                  onClick={handleSaveBrandPreset}
                >
                  {savingPreset ? "Saving..." : "Save Brand Preset"}
                </Button>
              </div>
            </div>
          </div>
        </CardContent>
      </Card>

      {/* Voice Profiles & Caption Colors */}
      <Card className="bg-card/90 border-border/70 shadow-sm">
        <CardHeader className="flex flex-row items-center justify-between space-y-0">
          <CardTitle>Voice Profiles &amp; Caption Colors</CardTitle>
          <Button variant="outline" size="sm" className="text-xs" onClick={handleAddSpeakerProfile}>
            + Add Speaker
          </Button>
        </CardHeader>
        <CardContent className="space-y-4">
          {/* My Voice Enrollment & Caption Accuracy Card */}
          <div
            data-testid="voice-enrollment-card"
            className="rounded-xl border border-border/70 bg-background/60 p-3.5 space-y-3.5"
          >
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <div>
                <p className="text-sm font-semibold">My Voice Enrollment &amp; Caption Accuracy</p>
                <p className="text-xs text-muted-foreground">
                  Enroll a short sample of your mic so captions reliably identify your voice vs teammates.
                </p>
              </div>
              <Badge
                data-testid="voice-enrollment-status"
                variant={voiceStatus.enrolled ? "default" : "secondary"}
                className={
                  voiceStatus.enrolled
                    ? "bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 text-[11px]"
                    : "text-[11px]"
                }
              >
                {voiceStatus.enrolled ? "Voiceprint Enrolled" : "Not Enrolled"}
              </Badge>
            </div>

            {voiceStatus.enrolled && (voiceStatus.sample_duration_s != null || voiceStatus.updated_at) && (
              <p className="text-[11px] text-muted-foreground">
                {voiceStatus.sample_duration_s != null && (
                  <span>Sample: {voiceStatus.sample_duration_s.toFixed(1)}s</span>
                )}
                {voiceStatus.sample_duration_s != null && voiceStatus.updated_at && " · "}
                {voiceStatus.updated_at && <span>Updated: {formatDate(voiceStatus.updated_at)}</span>}
              </p>
            )}

            <div className="flex items-center gap-2 flex-wrap">
              <Button
                type="button"
                size="sm"
                variant={recordingVoice ? "destructive" : "default"}
                data-testid="record-voice-sample-btn"
                className="text-xs"
                disabled={enrollingVoice}
                onClick={handleRecordVoiceSample}
              >
                {recordingVoice
                  ? `Stop & Enroll (${recordingSecondsLeft}s)`
                  : enrollingVoice
                    ? "Enrolling..."
                    : "Record 10s Voice Sample"}
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                data-testid="enroll-voice-file-btn"
                className="text-xs"
                disabled={enrollingVoice || recordingVoice}
                onClick={handleEnrollVoiceFromFile}
              >
                Enroll From Clip/Audio File
              </Button>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                data-testid="clear-voiceprint-btn"
                className="text-xs text-destructive"
                disabled={clearingVoice || !voiceStatus.enrolled}
                onClick={handleClearVoiceprint}
              >
                {clearingVoice ? "Clearing..." : "Clear Voiceprint"}
              </Button>
            </div>

            <Separator className="opacity-60" />

            {/* Caption Color Mode */}
            <div className="space-y-1.5">
              <p className="text-xs font-medium">Caption Color Mode</p>
              <div
                data-testid="caption-color-mode-toggle"
                className="grid grid-cols-1 sm:grid-cols-2 gap-2"
              >
                <button
                  type="button"
                  data-testid="caption-mode-simple"
                  aria-pressed={voiceStatus.caption_color_mode === "simple"}
                  onClick={() => handleCaptionColorModeChange("simple")}
                  className={`rounded-lg border px-3 py-2 text-left transition-colors cursor-pointer ${
                    voiceStatus.caption_color_mode === "simple"
                      ? "border-primary bg-primary/12 text-foreground"
                      : "border-border/70 bg-muted/30 text-muted-foreground hover:bg-muted/50"
                  }`}
                >
                  <div className="text-xs font-semibold">Simple 2-Color</div>
                  <div className="text-[11px] text-muted-foreground mt-0.5">
                    Me = Cyan, Everyone Else = Amber
                  </div>
                </button>
                <button
                  type="button"
                  data-testid="caption-mode-squad"
                  aria-pressed={voiceStatus.caption_color_mode === "squad"}
                  onClick={() => handleCaptionColorModeChange("squad")}
                  className={`rounded-lg border px-3 py-2 text-left transition-colors cursor-pointer ${
                    voiceStatus.caption_color_mode === "squad"
                      ? "border-primary bg-primary/12 text-foreground"
                      : "border-border/70 bg-muted/30 text-muted-foreground hover:bg-muted/50"
                  }`}
                >
                  <div className="text-xs font-semibold">Squad Colors (Per Teammate)</div>
                  <div className="text-[11px] text-muted-foreground mt-0.5">
                    Distinct color per speaker profile below
                  </div>
                </button>
              </div>
            </div>

            {/* Custom Gaming Glossary */}
            <div className="space-y-1.5">
              <p className="text-xs font-medium">Custom Gaming Glossary</p>
              <p className="text-[11px] text-muted-foreground">
                Comma-separated slang, callouts, and teammate names fed into Whisper initial_prompt &amp; Qwen3 proofreading.
              </p>
              <div className="flex gap-2">
                <input
                  type="text"
                  data-testid="custom-glossary-input"
                  aria-label="Custom Gaming Glossary"
                  className="flex-1 text-xs bg-muted border border-border rounded px-2.5 py-1.5"
                  placeholder="e.g. Baron, gank, diff, eco round, clutch, Tarkov, scav, penta"
                  value={voiceStatus.custom_glossary}
                  onChange={(e) =>
                    setVoiceStatus((prev) => ({ ...prev, custom_glossary: e.target.value }))
                  }
                  onBlur={() => handleSaveCustomGlossary(true)}
                />
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="text-xs"
                  disabled={savingGlossary}
                  onClick={() => handleSaveCustomGlossary(false)}
                >
                  {savingGlossary ? "Saving..." : "Save Glossary"}
                </Button>
              </div>
            </div>
          </div>

          <p className="text-xs text-muted-foreground">
            Customize display names and caption colors for you and your squadmates. Color-coded speakers appear in the Clip Editor and burned-in captions.
          </p>
          <div className="space-y-2">
            {speakerProfiles.map((profile, idx) => (
              <div
                key={profile.speaker_id}
                className="flex items-center gap-2 rounded-md border border-border/60 bg-muted/40 px-2.5 py-1.5 flex-wrap"
              >
                <input
                  type="color"
                  aria-label={`Speaker color ${profile.speaker_id}`}
                  value={profile.color}
                  onChange={e => updateSpeakerField(profile.speaker_id, { color: e.target.value })}
                  className="h-7 w-9 cursor-pointer rounded border border-border bg-transparent p-0.5 shrink-0"
                />
                <input
                  type="text"
                  aria-label={`Speaker name ${profile.speaker_id}`}
                  className="flex-1 min-w-[140px] text-xs bg-background border border-border rounded px-2.5 py-1.5"
                  placeholder={idx === 0 ? "You" : "Squadmate name (e.g. Alex, Jordan)"}
                  value={profile.name}
                  onChange={e => updateSpeakerField(profile.speaker_id, { name: e.target.value })}
                />
                <span
                  className="text-[11px] font-semibold px-2 py-0.5 rounded-full border bg-background/80 shrink-0"
                  style={{ borderColor: profile.color, color: profile.color }}
                >
                  ● {profile.name || profile.speaker_id}
                </span>
                <Button
                  variant="outline"
                  size="sm"
                  className="text-xs h-7 px-2.5"
                  disabled={savingSpeakerId === profile.speaker_id}
                  onClick={() => handleSaveSpeakerProfile(profile)}
                >
                  {savingSpeakerId === profile.speaker_id ? "Saving..." : "Save"}
                </Button>
                {idx >= 4 && (
                  <Button
                    variant="ghost"
                    size="sm"
                    className="text-xs h-7 px-2 text-destructive"
                    onClick={() => handleDeleteSpeakerProfile(profile.speaker_id, profile.name)}
                  >
                    Delete
                  </Button>
                )}
              </div>
            ))}
          </div>
        </CardContent>
      </Card>

      {/* Anti-Cheat-Safe Game Telemetry */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between space-y-0">
          <CardTitle>Anti-Cheat-Safe Game Telemetry</CardTitle>
          <div className="flex items-center gap-2">
            <Badge variant="outline" className="text-[11px]">
              {telemetryStatus?.recent_events_count ?? 0} recent events
            </Badge>
            <Button
              variant="outline"
              size="sm"
              className="text-xs"
              disabled={generatingCs2Gsi}
              onClick={handleGenerateCs2Gsi}
            >
              {generatingCs2Gsi ? "Writing..." : "Generate CS2 GSI Config"}
            </Button>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          <p className="text-xs text-muted-foreground">
            Zero memory reading, zero DLL injection, zero process hooks. Uses only official studio local APIs and read-only log/replay files to anchor exact kill, boss, and round timestamps.
          </p>
          <div className="flex flex-wrap gap-2 text-xs">
            <div className="flex items-center gap-1.5 rounded border border-border bg-muted/40 px-2.5 py-1.5">
              <div className={`w-2 h-2 rounded-full ${telemetryStatus?.league_live ? "bg-green-500" : "bg-blue-400"}`} />
              <span>League Live Client API</span>
              {telemetryStatus?.league_live && <Badge variant="default" className="text-[10px]">Live</Badge>}
            </div>
            <div className="flex items-center gap-1.5 rounded border border-border bg-muted/40 px-2.5 py-1.5">
              <div className="w-2 h-2 rounded-full bg-blue-400" />
              <span>PUBG Replay Metadata</span>
            </div>
            <div className="flex items-center gap-1.5 rounded border border-border bg-muted/40 px-2.5 py-1.5">
              <div className="w-2 h-2 rounded-full bg-blue-400" />
              <span>Minecraft/PoE/Tarkov Read-Only Logs</span>
            </div>
            <div className="flex items-center gap-1.5 rounded border border-border bg-muted/40 px-2.5 py-1.5">
              <div className={`w-2 h-2 rounded-full ${telemetryStatus?.cs2_gsi_installed ? "bg-green-500" : "bg-muted-foreground/50"}`} />
              <span>CS2 Official GSI</span>
              <Badge variant={telemetryStatus?.cs2_gsi_installed ? "default" : "secondary"} className="text-[10px]">
                {telemetryStatus?.cs2_gsi_installed ? "Installed" : "Optional"}
              </Badge>
            </div>
          </div>
          {Array.isArray(telemetryStatus?.active_collectors) && telemetryStatus.active_collectors.length > 0 && (
            <p className="text-[11px] text-muted-foreground">
              Active collectors: <span className="text-foreground">{telemetryStatus.active_collectors.join(", ")}</span>
            </p>
          )}
          <Separator />
          {(() => {
            const medalDetected = Boolean(
              telemetryStatus?.medal_installed ??
                telemetryStatus?.medal_detected ??
                telemetryStatus?.collectors?.medal?.installed ??
                telemetryStatus?.collectors?.medal?.detected
            );
            const medalClipsIndexed =
              telemetryStatus?.medal_clips_indexed ??
              telemetryStatus?.collectors?.medal?.clips_indexed ??
              0;
            return (
              <div
                data-testid="medal-telemetry-toggle"
                className="flex items-center justify-between gap-4 rounded-lg border border-border/70 bg-muted/30 px-3 py-2.5"
              >
                <div className="space-y-0.5">
                  <div className="flex items-center gap-2">
                    <span
                      className={`w-2 h-2 rounded-full ${
                        medalDetected ? "bg-green-500" : "bg-muted-foreground/50"
                      }`}
                    />
                    <p className="text-sm font-medium">Medal Bookmarks &amp; APM (Optional)</p>
                    <Badge
                      variant={medalDetected ? "default" : "secondary"}
                      className="text-[10px]"
                    >
                      {medalDetected
                        ? `Detected (${medalClipsIndexed} clips indexed)`
                        : "Not installed — OBS/Twitch users unaffected"}
                    </Badge>
                  </div>
                  <p className="text-xs text-muted-foreground">
                    Reads Medal&apos;s local bookmark &amp; APM store when present to boost highlight anchoring.
                  </p>
                </div>
                <Switch
                  checked={medalTelemetryEnabled}
                  onCheckedChange={handleToggleMedalTelemetry}
                  aria-label="Medal Bookmarks & APM (Optional)"
                />
              </div>
            );
          })()}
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
