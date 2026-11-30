import { useState, useEffect, useRef, useMemo, useCallback } from "react";
import { invoke, convertFileSrc } from "@tauri-apps/api/core";
import { save } from "@tauri-apps/plugin-dialog";
import { useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";
import { Separator } from "@/components/ui/separator";
import { Switch } from "@/components/ui/switch";
import type { Clip, KeyMoment, SegmentSource } from "@/types";

const VOICE_PRESETS = [
  { id: "none", name: "Original" },
  { id: "deep", name: "Deep Voice" },
  { id: "chipmunk", name: "Chipmunk" },
  { id: "echo", name: "Echo" },
  { id: "reverb", name: "Reverb" },
  { id: "slowmo", name: "Slow-mo Voice" },
];

const CAPTION_STYLES = [
  { id: "bold", name: "Bold White" },
  { id: "bar", name: "Black Bar" },
  { id: "karaoke", name: "Karaoke" },
  { id: "hormozi", name: "One Word" },
];

const TRANSITIONS = [
  { id: "cut", name: "Hard Cut" },
  { id: "fade", name: "Crossfade" },
  { id: "wipe", name: "Wipe" },
  { id: "zoom", name: "Zoom Through" },
  { id: "glitch", name: "Glitch" },
];

const SPEEDS = [0.5, 0.75, 1.0, 1.25, 1.5, 2.0];

const VERTICAL_LAYOUTS = [
  { id: "center", name: "Center Crop" },
  { id: "blur_canvas", name: "Blur Canvas (Full HUD)" },
  { id: "split_focus", name: "Split Focus (HUD Inset)" },
] as const;

type VerticalLayout = (typeof VERTICAL_LAYOUTS)[number]["id"];

function isVerticalLayout(value: string): value is VerticalLayout {
  return value === "center" || value === "blur_canvas" || value === "split_focus";
}

const WATERMARK_POSITIONS = [
  { id: "bottom_right", name: "Bottom Right" },
  { id: "bottom_left", name: "Bottom Left" },
  { id: "top_right", name: "Top Right" },
  { id: "top_left", name: "Top Left" },
] as const;

const DEFAULT_MEME_TEXTS: Array<{ id: string; text: string; style: string }> = [
  { id: "wait_for_it", text: "WAIT FOR IT", style: "impact" },
  { id: "cooked", text: "COOKED", style: "impact" },
  { id: "clutch", text: "CLUTCH", style: "impact" },
  { id: "no_way", text: "NO WAY", style: "impact" },
  { id: "rip", text: "RIP", style: "impact" },
  { id: "diff", text: "DIFF", style: "impact" },
  { id: "1000_iq", text: "1000 IQ", style: "impact" },
];

const FAVORITES_STORAGE_KEY = "gamepilot_giphy_favorites_v1";

interface NativeAssetsResponse {
  builtin_meme_texts?: Array<{ id: string; text: string; style: string; color?: string }>;
  meme_texts?: Array<{ id: string; text: string; style: string }>;
  badges?: Array<{ id: string; label: string }>;
  local_stickers: Array<{ name: string; path: string }>;
  local_sfx: Array<{ name: string; path: string }>;
  local_music: Array<{ name: string; path: string }>;
  stickers_dir: string;
  sfx_dir: string;
  music_dir: string;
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

interface GiphyFavoriteItem {
  id: string;
  kind: "gifs" | "stickers" | "text";
  title: string;
  url: string;
  preview: string;
}

function loadGiphyFavorites(): GiphyFavoriteItem[] {
  try {
    const raw = window.localStorage.getItem(FAVORITES_STORAGE_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (item): item is GiphyFavoriteItem =>
        typeof item === "object" &&
        item !== null &&
        typeof (item as GiphyFavoriteItem).id === "string" &&
        typeof (item as GiphyFavoriteItem).url === "string"
    );
  } catch {
    return [];
  }
}

function saveGiphyFavorites(items: GiphyFavoriteItem[]): void {
  try {
    window.localStorage.setItem(FAVORITES_STORAGE_KEY, JSON.stringify(items));
  } catch {
    /* ignore storage quota errors */
  }
}

interface AudioTrackItem {
  index: number;
  label: string;
  path: string;
  mean_db: number;
  default_volume: number;
  volume: number;
  muted: boolean;
}

interface CaptionSegment {
  start: number;
  end: number;
  text: string;
}

function markerColor(type: string): string {
  const t = type.toLowerCase();
  if (t === "kill" || t === "multi_kill") return "bg-green-500";
  if (t === "death") return "bg-red-500";
  if (t === "reaction" || t === "whisper") return "bg-yellow-400";
  if (t === "audio_peak" || t === "audio") return "bg-orange-500";
  if (t === "motion") return "bg-purple-500";
  return "bg-blue-500";
}

function parseTranscriptSegments(raw: string | null | undefined): CaptionSegment[] {
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function AudioBrowser({
  onAdd,
  localSfx,
  sfxDir,
}: {
  onAdd: (source: SegmentSource) => void;
  localSfx: Array<{ name: string; path: string }>;
  sfxDir: string;
}) {
  const [tab, setTab] = useState<"sfx" | "trending" | "freesound">("sfx");
  const [sfxList, setSfxList] = useState<Array<{ id: string; name: string; path: string; size_kb: number }>>([]);
  const [trendingSounds, setTrendingSounds] = useState<Array<{ title: string; author?: string; artist?: string; rank?: number; user_count?: number; play_url: string }>>([]);
  const [freesoundQuery, setFreesoundQuery] = useState("gaming");
  const [freesoundList, setFreesoundList] = useState<Array<{ id: number; name: string; username: string; duration: number; previewUrl: string }>>([]);
  const [loading, setLoading] = useState(false);

  const loadSfx = async () => {
    try {
      const result = await invoke<{ sounds: typeof sfxList }>("get_sfx_list");
      setSfxList(result.sounds || []);
    } catch { setSfxList([]); }
  };

  const loadTrending = async () => {
    setLoading(true);
    try {
      const key = await invoke<string | null>("get_preference", { key: "scrapebadger_api_key" }).catch(() => null);
      if (!key) { toast.error("Set ScrapeBadger API key in Settings first"); setLoading(false); return; }
      const result = await invoke<{ songs?: typeof trendingSounds }>("proxy_trending_sounds", { apiKey: key });
      setTrendingSounds(result.songs || []);
    } catch (e) { toast.error(`Failed to load trending: ${e}`); }
    setLoading(false);
  };

  const searchFreesound = async (q: string) => {
    setLoading(true);
    try {
      const key = await invoke<string | null>("get_preference", { key: "freesound_api_key" }).catch(() => null);
      if (!key) { toast.error("Set free Freesound API key in Settings first"); setLoading(false); return; }
      const res = await invoke<{ results?: Array<{ id: number; name: string; username: string; duration: number; previews?: Record<string, string> }> }>(
        "proxy_freesound",
        { query: q || "gaming sfx", apiKey: key }
      );
      setFreesoundList((res.results || []).map(r => ({
        id: r.id,
        name: r.name,
        username: r.username,
        duration: r.duration,
        previewUrl: r.previews?.["preview-hq-mp3"] || r.previews?.["preview-lq-mp3"] || "",
      })).filter(r => Boolean(r.previewUrl)));
    } catch (e) { toast.error(`Freesound error: ${e}`); }
    setLoading(false);
  };

  const addLocalAudio = async () => {
    try {
      const picked = await (await import("@tauri-apps/plugin-dialog")).open({
        multiple: false,
        filters: [{ name: "Audio", extensions: ["mp3", "wav", "m4a", "ogg", "flac"] }],
      });
      if (typeof picked === "string" && picked) {
        const name = picked.split(/[/\\]/).pop() || "Local Audio";
        onAdd({ type: "audio", path: picked, url: picked, name, artist: "Local File" });
        toast.success(`Added local audio "${name}" — click Apply & Render Preview to mix`);
      }
    } catch (e) { toast.error(`Audio import failed: ${e}`); }
  };

  useEffect(() => { loadSfx(); }, []);

  return (
    <div className="space-y-2">
      <div className="flex gap-1">
        <Button variant={tab === "sfx" ? "default" : "outline"} size="sm" className="text-xs flex-1" onClick={() => setTab("sfx")}>SFX</Button>
        <Button variant={tab === "trending" ? "default" : "outline"} size="sm" className="text-xs flex-1" onClick={() => { setTab("trending"); if (trendingSounds.length === 0) loadTrending(); }}>Trending</Button>
        <Button variant={tab === "freesound" ? "default" : "outline"} size="sm" className="text-xs flex-1" onClick={() => { setTab("freesound"); if (freesoundList.length === 0) searchFreesound(freesoundQuery); }}>Freesound</Button>
      </div>
      <Button variant="outline" size="sm" className="w-full text-xs h-7" onClick={addLocalAudio}>
        Import Local Audio / Music...
      </Button>

      {tab === "sfx" && (
        <div className="space-y-2">
          <div className="space-y-1 max-h-40 overflow-y-auto">
            {sfxList.length === 0 && localSfx.length === 0 && (
              <p className="text-xs text-muted-foreground">No sound effects loaded. Check clip processing status.</p>
            )}
            {sfxList.map(s => (
              <div key={s.id} className="flex items-center justify-between bg-muted/50 rounded px-2 py-1">
                <span className="text-xs truncate">{s.name}</span>
                <div className="flex gap-1 shrink-0">
                  <Button variant="ghost" size="sm" className="text-xs h-5 px-1" onClick={() => {
                    const audio = new Audio(convertFileSrc(s.path));
                    audio.play().catch(() => toast.error("Cannot play audio"));
                  }}>Play</Button>
                  <Button variant="ghost" size="sm" className="text-xs h-5 px-1" onClick={() => { onAdd({ type: "sfx", preset_id: s.id, name: s.name }); toast.success(`Added ${s.name} — click Apply & Render Preview`); }}>Add</Button>
                </div>
              </div>
            ))}
          </div>

          <div className="space-y-1 pt-1 border-t border-border/60">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-medium text-muted-foreground">Local SFX ({localSfx.length})</span>
              {sfxDir && (
                <Button variant="ghost" size="sm" className="text-[11px] h-5 px-1.5" onClick={() => invoke("shell_open", { path: sfxDir }).catch(() => {})}>
                  Open Folder
                </Button>
              )}
            </div>
            {localSfx.length === 0 ? (
              <p className="text-[11px] text-muted-foreground">Drop .wav or .mp3 files into your local SFX folder for instant zero-key sounds.</p>
            ) : (
              <div className="space-y-1 max-h-28 overflow-y-auto">
                {localSfx.map(s => (
                  <div key={s.path} className="flex items-center justify-between bg-muted/40 rounded px-2 py-1">
                    <span className="text-xs truncate">{s.name}</span>
                    <div className="flex gap-1 shrink-0">
                      <Button variant="ghost" size="sm" className="text-xs h-5 px-1" onClick={() => {
                        const audio = new Audio(convertFileSrc(s.path));
                        audio.play().catch(() => toast.error("Cannot play audio"));
                      }}>Play</Button>
                      <Button variant="ghost" size="sm" className="text-xs h-5 px-1" onClick={() => {
                        onAdd({ type: "audio", path: s.path, url: s.path, name: s.name, artist: "Local SFX" });
                        toast.success(`Added local SFX "${s.name}"`);
                      }}>Add</Button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {tab === "trending" && (
        <div className="space-y-1 max-h-48 overflow-y-auto">
          {loading && <p className="text-xs text-muted-foreground">Loading trending sounds...</p>}
          {!loading && trendingSounds.length === 0 && <p className="text-xs text-muted-foreground">No trending sounds. Set ScrapeBadger API key in Settings.</p>}
          {trendingSounds.map((s, i) => {
            const creator = s.author || s.artist || "TikTok Audio";
            const uses = typeof s.user_count === "number" ? `${(s.user_count / 1000).toFixed(0)}K uses` : "";
            return (
              <div key={i} className="flex items-center justify-between bg-muted/50 rounded px-2 py-1">
                <div className="min-w-0 flex-1">
                  <p className="text-xs font-medium truncate">{s.title}</p>
                  <p className="text-xs text-muted-foreground truncate">{creator}{uses ? ` · ${uses}` : ""}</p>
                </div>
                <div className="flex gap-1 shrink-0">
                  <Button variant="ghost" size="sm" className="text-xs h-5 px-1" onClick={() => {
                    const audio = new Audio(s.play_url);
                    audio.play().catch(() => toast.error("Cannot play preview stream"));
                  }}>Play</Button>
                  <Button variant="ghost" size="sm" className="text-xs h-5 px-1" onClick={() => { onAdd({ type: "audio", url: s.play_url, name: s.title, artist: creator }); toast.success(`Added "${s.title}" — click Apply & Render Preview`); }}>Add</Button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {tab === "freesound" && (
        <div className="space-y-1.5">
          <div className="flex gap-1">
            <input
              type="text"
              className="flex-1 text-xs bg-muted border border-border rounded px-2 py-1"
              placeholder="Search free CC audio..."
              value={freesoundQuery}
              onChange={e => setFreesoundQuery(e.target.value)}
              onKeyDown={e => { if (e.key === "Enter") searchFreesound(freesoundQuery); }}
            />
            <Button variant="outline" size="sm" className="text-xs h-7" onClick={() => searchFreesound(freesoundQuery)}>Go</Button>
          </div>
          <div className="space-y-1 max-h-40 overflow-y-auto">
            {loading && <p className="text-xs text-muted-foreground">Searching Freesound...</p>}
            {!loading && freesoundList.length === 0 && <p className="text-xs text-muted-foreground">Set a free Freesound API key in Settings to search Creative Commons audio.</p>}
            {freesoundList.map(s => (
              <div key={s.id} className="flex items-center justify-between bg-muted/50 rounded px-2 py-1">
                <div className="min-w-0 flex-1">
                  <p className="text-xs font-medium truncate">{s.name}</p>
                  <p className="text-[11px] text-muted-foreground truncate">{s.username} · {s.duration.toFixed(1)}s</p>
                </div>
                <div className="flex gap-1 shrink-0">
                  <Button variant="ghost" size="sm" className="text-xs h-5 px-1" onClick={() => {
                    const audio = new Audio(s.previewUrl);
                    audio.play().catch(() => toast.error("Cannot play audio"));
                  }}>Play</Button>
                  <Button variant="ghost" size="sm" className="text-xs h-5 px-1" onClick={() => { onAdd({ type: "audio", url: s.previewUrl, name: s.name, artist: s.username }); toast.success(`Added "${s.name}"`); }}>Add</Button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function GiphyBrowser({
  onAdd,
  nativeAssets,
  memeText,
  memeTextStartS,
  onMemeTextChange,
  onMemeTextStartChange,
}: {
  onAdd: (source: SegmentSource) => void;
  nativeAssets: NativeAssetsResponse | null;
  memeText: string;
  memeTextStartS: number;
  onMemeTextChange: (text: string) => void;
  onMemeTextStartChange: (sec: number) => void;
}) {
  const [kind, setKind] = useState<"gifs" | "stickers" | "text" | "favorites">("gifs");
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [results, setResults] = useState<Array<{ id: string; title: string; url: string; preview: string }>>([]);
  const [favorites, setFavorites] = useState<GiphyFavoriteItem[]>(loadGiphyFavorites);
  const [hasGiphyKey, setHasGiphyKey] = useState<boolean | null>(null);
  const [loading, setLoading] = useState(false);

  const memePresets = nativeAssets?.builtin_meme_texts?.length
    ? nativeAssets.builtin_meme_texts
    : nativeAssets?.meme_texts?.length
      ? nativeAssets.meme_texts
      : DEFAULT_MEME_TEXTS;
  const localStickers = nativeAssets?.local_stickers ?? [];
  const badges = nativeAssets?.badges ?? [];

  const toggleFavorite = (item: GiphyFavoriteItem) => {
    setFavorites(prev => {
      const exists = prev.some(f => f.id === item.id && f.url === item.url);
      const next = exists
        ? prev.filter(f => !(f.id === item.id && f.url === item.url))
        : [item, ...prev];
      saveGiphyFavorites(next);
      return next;
    });
  };

  const isFavorited = (id: string, url: string) => favorites.some(f => f.id === id && f.url === url);

  const search = async (
    q: string,
    mediaKind: "gifs" | "stickers" | "text" = kind === "favorites" ? "gifs" : kind,
    nextOffset = 0,
    append = false,
    silentIfNoKey = false
  ) => {
    setLoading(true);
    try {
      const key = await invoke<string | null>("get_preference", { key: "giphy_api_key" }).catch(() => null);
      if (!key) {
        setHasGiphyKey(false);
        setResults([]);
        if (!silentIfNoKey) {
          toast.error("Set GIPHY API key in Settings for cloud search, or use Native Meme Text & Local Stickers above");
        }
        setLoading(false);
        return;
      }
      setHasGiphyKey(true);
      type GiphyApiRes = {
        data?: Array<{
          id: string;
          title?: string;
          images?: { fixed_height?: { url?: string }; fixed_height_still?: { url?: string } };
        }>;
      };
      const result: GiphyApiRes =
        mediaKind === "text"
          ? await invoke<GiphyApiRes>("proxy_giphy_text", { apiKey: key, query: q || "gg" })
          : await invoke<GiphyApiRes>("proxy_giphy", {
              endpoint: q ? `${mediaKind}/search` : `${mediaKind}/trending`,
              query: q || "",
              apiKey: key,
              offset: nextOffset,
            });
      const mapped = (result.data || []).map(g => ({
        id: g.id,
        title: g.title || (mediaKind === "text" ? "Animated Text" : "GIF"),
        url: g.images?.fixed_height?.url || "",
        preview: g.images?.fixed_height_still?.url || g.images?.fixed_height?.url || "",
      })).filter(g => Boolean(g.url));
      setResults(prev => append ? [...prev, ...mapped] : mapped);
      setOffset(nextOffset);
    } catch (e) {
      if (!silentIfNoKey) toast.error(`GIPHY error: ${e}`);
    }
    setLoading(false);
  };

  useEffect(() => {
    if (kind !== "favorites") {
      search(query, kind, 0, false, true);
    }
  }, [kind]);

  const addGiphyItem = (
    item: { id: string; title: string; url: string },
    itemKind: "gifs" | "stickers" | "text"
  ) => {
    onAdd(
      itemKind === "stickers" || itemKind === "text"
        ? { type: "sticker", giphy_id: item.id, url: item.url }
        : { type: "gif", giphy_id: item.id, url: item.url, width: 320, height: 320 }
    );
    toast.success(`Added ${itemKind === "stickers" ? "Sticker" : itemKind === "text" ? "Animated Text" : "GIF"} "${item.title}" — click Apply & Render Preview`);
  };

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <span className="text-xs font-semibold">Stickers &amp; GIFs</span>
        <Badge variant="secondary" className="text-[10px]">Zero-Key Native</Badge>
      </div>

      {/* Zero-Key Native Animated Meme Text */}
      <div className="space-y-1.5 rounded-md bg-muted/40 border border-border/60 p-2">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-medium">Native Animated Meme Text</span>
          {memeText && (
            <Button variant="ghost" size="sm" className="h-5 px-1.5 text-[10px]" onClick={() => onMemeTextChange("")}>
              Clear
            </Button>
          )}
        </div>
        <div className="flex flex-wrap gap-1">
          {memePresets.map(m => {
            const active = memeText === m.text;
            return (
              <Button
                key={m.id}
                variant={active ? "default" : "outline"}
                size="sm"
                className="h-6 px-2 text-[11px] font-bold tracking-wide"
                onClick={() => {
                  const next = active ? "" : m.text;
                  onMemeTextChange(next);
                  if (next) toast.success(`Meme text "${next}" armed — click Apply & Render Preview`);
                }}
              >
                {m.text}
              </Button>
            );
          })}
        </div>
        <div className="flex gap-1.5 items-center pt-0.5">
          <input
            type="text"
            aria-label="Meme Text"
            className="flex-1 text-xs bg-background border border-border rounded px-2 py-1"
            placeholder="Custom impact text..."
            value={memeText}
            onChange={e => onMemeTextChange(e.target.value)}
          />
          <input
            type="number"
            aria-label="Meme Text Start (s)"
            min={0}
            step={0.5}
            className="w-16 text-xs bg-background border border-border rounded px-1.5 py-1 tabular-nums"
            title="Start time (seconds)"
            value={memeTextStartS}
            onChange={e => onMemeTextStartChange(Math.max(0, Number(e.target.value) || 0))}
          />
        </div>
        {badges.length > 0 && (
          <div className="flex flex-wrap gap-1 pt-1">
            {badges.map(b => (
              <Badge
                key={b.id}
                variant="outline"
                className="text-[10px] cursor-pointer hover:bg-muted"
                onClick={() => {
                  onAdd({ type: "text", content: b.label, style: "badge" });
                  toast.success(`Added badge "${b.label}"`);
                }}
              >
                + {b.label}
              </Badge>
            ))}
          </div>
        )}
      </div>

      {/* Zero-Key Local Stickers */}
      <div className="space-y-1.5">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-medium text-muted-foreground">Local Stickers ({localStickers.length})</span>
          {nativeAssets?.stickers_dir && (
            <Button
              variant="ghost"
              size="sm"
              className="h-5 px-1.5 text-[11px]"
              onClick={() => invoke("shell_open", { path: nativeAssets.stickers_dir }).catch(() => {})}
            >
              Open Folder
            </Button>
          )}
        </div>
        {localStickers.length === 0 ? (
          <p className="text-[11px] text-muted-foreground">
            Drop PNG/GIF stickers into your local stickers folder for 0-key overlays.
          </p>
        ) : (
          <div className="grid grid-cols-3 gap-1 max-h-28 overflow-y-auto">
            {localStickers.map(st => (
              <div
                key={st.path}
                className="relative group cursor-pointer rounded overflow-hidden bg-muted/40 border border-border/50"
                title={st.name}
                onClick={() => {
                  onAdd({ type: "image", path: st.path });
                  toast.success(`Added local sticker "${st.name}"`);
                }}
              >
                <img src={convertFileSrc(st.path)} alt={st.name} className="w-full h-14 object-contain p-0.5" />
                <div className="pointer-events-none absolute inset-0 bg-black/50 opacity-0 group-hover:opacity-100 flex items-center justify-center transition-opacity">
                  <span className="text-white text-[10px]">Add</span>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <Separator />

      {/* Optional GIPHY Cloud Browser (GIFs / Stickers / Text / Favorites) */}
      <div className="space-y-2">
        <div className="flex gap-1">
          <Button variant={kind === "gifs" ? "default" : "outline"} size="sm" className="text-xs flex-1 h-7 px-1.5" onClick={() => setKind("gifs")}>GIFs</Button>
          <Button variant={kind === "stickers" ? "default" : "outline"} size="sm" className="text-xs flex-1 h-7 px-1.5" onClick={() => setKind("stickers")}>Stickers</Button>
          <Button variant={kind === "text" ? "default" : "outline"} size="sm" className="text-xs flex-1 h-7 px-1.5" onClick={() => setKind("text")}>Text</Button>
          <Button variant={kind === "favorites" ? "default" : "outline"} size="sm" className="text-xs h-7 px-2" onClick={() => setKind("favorites")}>
            ★ {favorites.length}
          </Button>
        </div>

        {kind !== "favorites" && (
          <div className="flex gap-1">
            <input
              type="text"
              aria-label="Search GIPHY"
              className="flex-1 text-xs bg-muted border border-border rounded px-2 py-1"
              placeholder={kind === "stickers" ? "Search Stickers..." : kind === "text" ? "Search Animated Text..." : "Search GIFs..."}
              value={query}
              onChange={e => setQuery(e.target.value)}
              onKeyDown={e => { if (e.key === "Enter") search(query, kind, 0, false, false); }}
            />
            <Button variant="outline" size="sm" className="text-xs" onClick={() => search(query, kind, 0, false, false)}>Search</Button>
          </div>
        )}

        {kind === "favorites" ? (
          <div className="grid grid-cols-3 gap-1 max-h-44 overflow-y-auto">
            {favorites.length === 0 ? (
              <p className="col-span-3 text-xs text-muted-foreground">Click ★ on any GIPHY item to save it to local Favorites.</p>
            ) : (
              favorites.map(f => (
                <div
                  key={`fav-${f.id}-${f.url}`}
                  className="relative group cursor-pointer rounded overflow-hidden bg-muted/40"
                  onClick={() => addGiphyItem(f, f.kind)}
                >
                  <img src={f.preview || f.url} alt={f.title} className="w-full h-16 object-cover" />
                  <button
                    type="button"
                    aria-label={`Unfavorite ${f.title}`}
                    className="absolute top-0.5 right-0.5 bg-black/70 text-yellow-400 rounded px-1 text-[10px] leading-tight"
                    onClick={e => { e.stopPropagation(); toggleFavorite(f); }}
                  >
                    ★
                  </button>
                </div>
              ))
            )}
          </div>
        ) : (
          <>
            <div className="grid grid-cols-3 gap-1 max-h-44 overflow-y-auto">
              {loading && results.length === 0 && <p className="col-span-3 text-xs text-muted-foreground">Loading...</p>}
              {!loading && hasGiphyKey === false && (
                <p className="col-span-3 text-[11px] text-muted-foreground">
                  Optional: add a free GIPHY key in Settings for cloud GIFs, Stickers &amp; Text. Native Meme Text &amp; Local Stickers above work without a key.
                </p>
              )}
              {results.map(g => {
                const fav = isFavorited(g.id, g.url);
                return (
                  <div
                    key={`${g.id}-${g.url}`}
                    className="relative group cursor-pointer rounded overflow-hidden bg-muted/40"
                    onClick={() => addGiphyItem(g, kind)}
                  >
                    <img src={g.preview || g.url} alt={g.title} className="w-full h-16 object-cover" loading="lazy" />
                    <button
                      type="button"
                      aria-label={fav ? `Remove ${g.title} from favorites` : `Save ${g.title} to favorites`}
                      className={`absolute top-0.5 right-0.5 z-10 bg-black/70 rounded px-1 text-[10px] leading-tight ${fav ? "text-yellow-400" : "text-white/70 opacity-0 group-hover:opacity-100"}`}
                      onClick={e => {
                        e.stopPropagation();
                        toggleFavorite({ id: g.id, kind, title: g.title, url: g.url, preview: g.preview });
                      }}
                    >
                      {fav ? "★" : "☆"}
                    </button>
                    <div className="pointer-events-none absolute inset-0 bg-black/50 opacity-0 group-hover:opacity-100 flex items-center justify-center transition-opacity">
                      <span className="text-white text-xs">Add</span>
                    </div>
                  </div>
                );
              })}
            </div>
            {results.length > 0 && kind !== "text" && (
              <Button variant="ghost" size="sm" className="w-full text-xs h-6" disabled={loading} onClick={() => search(query, kind, offset + 20, true, false)}>
                {loading ? "Loading..." : "Load More"}
              </Button>
            )}
          </>
        )}
      </div>
    </div>
  );
}

export function ClipEditor() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const clipId = searchParams.get("clipId");

  const [clip, setClip] = useState<Clip | null>(null);
  const [moments, setMoments] = useState<KeyMoment[]>([]);
  const [compSegments, setCompSegments] = useState<Array<{ id: string; type: string; source: SegmentSource }>>([]);
  const [audioTracks, setAudioTracks] = useState<AudioTrackItem[]>([]);
  const [loadingTracks, setLoadingTracks] = useState(false);

  const [viewMode, setViewMode] = useState<"original" | "ai" | "custom">("original");
  const [customPreviewPath, setCustomPreviewPath] = useState<string | null>(null);
  const [renderingPreview, setRenderingPreview] = useState(false);
  const [generatingAiEdit, setGeneratingAiEdit] = useState(false);

  const [format, setFormat] = useState<"16:9" | "9:16">("16:9");
  const [verticalLayout, setVerticalLayout] = useState<VerticalLayout>("center");
  const [cropX, setCropX] = useState(0.5);
  const [captionsOn, setCaptionsOn] = useState(true);
  const [trackSubject, setTrackSubject] = useState(true);
  const [voicePreset, setVoicePreset] = useState("none");
  const [captionStyle, setCaptionStyle] = useState("bold");
  const [transition, setTransition] = useState("cut");
  const [playbackSpeed, setPlaybackSpeed] = useState(1.0);
  const [trimStartOffset, setTrimStartOffset] = useState(0);
  const [trimEndOffset, setTrimEndOffset] = useState(0);
  const [currentTime, setCurrentTime] = useState(0);
  const [isPlaying, setIsPlaying] = useState(false);

  const [editedCaptions, setEditedCaptions] = useState<CaptionSegment[]>([]);
  const [captionsModified, setCaptionsModified] = useState(false);

  const [nativeAssets, setNativeAssets] = useState<NativeAssetsResponse | null>(null);
  const [brandPresets, setBrandPresets] = useState<BrandPreset[]>([]);
  const [selectedPresetId, setSelectedPresetId] = useState("");

  const [memeText, setMemeText] = useState("");
  const [memeTextStartS, setMemeTextStartS] = useState(0.5);

  const [musicPath, setMusicPath] = useState("");
  const [musicVolume, setMusicVolume] = useState(0.25);
  const [autoDuckMusic, setAutoDuckMusic] = useState(true);
  const [normalizeLufs, setNormalizeLufs] = useState(true);

  const [watermarkText, setWatermarkText] = useState("");
  const [watermarkPos, setWatermarkPos] = useState("bottom_right");
  const [discordFit, setDiscordFit] = useState(false);
  const [exportingPack, setExportingPack] = useState(false);
  const [lastExportPack, setLastExportPack] = useState<ExportPackResult | null>(null);

  const [exportCodec, setExportCodec] = useState<"h264" | "hevc">("h264");
  const [exportQuality, setExportQuality] = useState<"original" | "1080p" | "4k">("original");
  const [editorTab, setEditorTab] = useState("effects");
  const [exporting, setExporting] = useState(false);

  const videoRef = useRef<HTMLVideoElement>(null);
  // Multi-track synced HTMLAudioElement + Web Audio GainNode refs for real-time >100% boost!
  const audioCtxRef = useRef<AudioContext | null>(null);
  const trackNodesRef = useRef<Map<number, { el: HTMLAudioElement; gain: GainNode }>>(new Map());

  const addToComposition = (source: SegmentSource) => {
    setCompSegments(prev => [...prev, { id: crypto.randomUUID(), type: source.type, source }]);
  };

  useEffect(() => {
    invoke<NativeAssetsResponse>("list_native_assets")
      .then(res => setNativeAssets(res))
      .catch(() => {});
    invoke<BrandPreset[]>("list_brand_presets")
      .then(res => setBrandPresets(Array.isArray(res) ? res : []))
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (!clipId) return;
    setCustomPreviewPath(null);
    setViewMode("original");
    setTrimStartOffset(0);
    setTrimEndOffset(0);
    setLastExportPack(null);
    setCaptionsModified(false);

    invoke<Clip>("get_clip", { clipId }).then((c) => {
      setClip(c);
      const dur = Math.max(1, ((c.duration_ms ?? (c.end_time_ms - c.start_time_ms)) / 1000));
      setTrimEndOffset(Math.round(dur * 10) / 10);
      setEditedCaptions(parseTranscriptSegments(c.transcript_segments));
      if (c.edited_clip_path) {
        setViewMode("ai");
      }
    }).catch(() => {});

    invoke<Array<Record<string, unknown>>>("get_clip_signals", { clipId }).then(signals => {
      setMoments(signals.map(s => ({
        timestamp_ms: (s.timestamp_ms as number) ?? 0,
        type: ((s.signal_type as string) ?? "event") as KeyMoment["type"],
        label: (s.signal_data as string) ?? "",
        confidence: (s.signal_value as number) ?? 0,
        signals: [s.signal_type as string],
      })));
    }).catch(() => {});

    setLoadingTracks(true);
    invoke<{ tracks: Array<{ index: number; label: string; path: string; mean_db: number; default_volume: number }> }>(
      "get_clip_audio_tracks",
      { clipId }
    )
      .then((res) => {
        const list = (res?.tracks || []).map((t) => ({
          ...t,
          volume: t.default_volume ?? (t.index === 0 ? 1.0 : 0.0),
          muted: t.index !== 0 && (t.default_volume ?? 0) === 0,
        }));
        setAudioTracks(list);
      })
      .catch(() => setAudioTracks([]))
      .finally(() => setLoadingTracks(false));
  }, [clipId]);

  const useLiveMultiTrackMixer = audioTracks.length > 1 && viewMode === "original";

  // Build / tear down Web Audio mixer elements whenever audioTracks change
  useEffect(() => {
    const prevNodes = trackNodesRef.current;
    prevNodes.forEach(({ el }) => {
      el.pause();
      el.src = "";
    });
    prevNodes.clear();

    if (audioTracks.length <= 1) return;

    const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    if (!audioCtxRef.current && AudioCtx) {
      audioCtxRef.current = new AudioCtx();
    }
    const ctx = audioCtxRef.current;
    if (!ctx) return;

    for (const tr of audioTracks) {
      const el = new Audio(convertFileSrc(tr.path));
      el.crossOrigin = "anonymous";
      el.preload = "auto";
      const src = ctx.createMediaElementSource(el);
      const gain = ctx.createGain();
      gain.gain.value = tr.muted ? 0 : tr.volume;
      src.connect(gain);
      gain.connect(ctx.destination);
      prevNodes.set(tr.index, { el, gain });
    }

    return () => {
      prevNodes.forEach(({ el }) => {
        el.pause();
        el.src = "";
      });
      prevNodes.clear();
    };
  }, [audioTracks.map(t => `${t.index}:${t.path}`).join("|")]);

  // Update real-time GainNode values on slider/mute drag
  useEffect(() => {
    for (const tr of audioTracks) {
      const node = trackNodesRef.current.get(tr.index);
      if (node) {
        node.gain.gain.value = tr.muted ? 0 : tr.volume;
      }
    }
  }, [audioTracks]);

  // Apply playbackRate to video & synced audio tracks
  useEffect(() => {
    if (videoRef.current) {
      videoRef.current.playbackRate = playbackSpeed;
    }
    trackNodesRef.current.forEach(({ el }) => {
      el.playbackRate = playbackSpeed;
    });
  }, [playbackSpeed]);

  const syncTracksToVideo = useCallback((action: "play" | "pause" | "seek") => {
    const v = videoRef.current;
    if (!v || !useLiveMultiTrackMixer) return;
    if (audioCtxRef.current && audioCtxRef.current.state === "suspended") {
      audioCtxRef.current.resume().catch(() => {});
    }
    trackNodesRef.current.forEach(({ el }) => {
      if (Math.abs(el.currentTime - v.currentTime) > 0.15 || action === "seek") {
        try { el.currentTime = v.currentTime; } catch {}
      }
      el.playbackRate = v.playbackRate;
      if (action === "play") {
        el.play().catch(() => {});
      } else if (action === "pause") {
        el.pause();
      }
    });
  }, [useLiveMultiTrackMixer]);

  const clipDurationSec = useMemo(() => {
    if (!clip) return 10;
    return Math.max(1, ((clip.duration_ms ?? (clip.end_time_ms - clip.start_time_ms)) / 1000));
  }, [clip]);

  const originalCaptionSegments = useMemo(
    () => parseTranscriptSegments(clip?.transcript_segments),
    [clip?.transcript_segments]
  );

  const activeCaptionText = useMemo(() => {
    if (!captionsOn || !clip || viewMode === "ai" || viewMode === "custom") return "";
    const absSec = (clip.start_time_ms / 1000) + currentTime;
    const hit = editedCaptions.find(s => absSec >= s.start - 0.1 && absSec <= s.end + 0.15);
    if (!hit) return "";
    if (captionStyle === "hormozi") {
      const words = hit.text.trim().split(/\s+/);
      if (words.length <= 1) return hit.text.toUpperCase();
      const span = Math.max(0.2, hit.end - hit.start);
      const frac = Math.min(0.999, Math.max(0, (absSec - hit.start) / span));
      return words[Math.floor(frac * words.length)].toUpperCase();
    }
    return hit.text;
  }, [captionsOn, clip, viewMode, currentTime, editedCaptions, captionStyle]);

  const activePath =
    viewMode === "custom" && customPreviewPath ? customPreviewPath :
    viewMode === "ai" && clip?.edited_clip_path ? clip.edited_clip_path :
    clip?.clip_path ? clip.clip_path :
    clip?.source_video;

  const hasExtractedClip = Boolean(
    (viewMode === "custom" && customPreviewPath) ||
    (viewMode === "ai" && clip?.edited_clip_path) ||
    clip?.clip_path
  );
  const videoSrc = activePath ? convertFileSrc(activePath) : undefined;

  const effectiveTrimRangeMs = () => {
    if (!clip) return { startMs: 0, endMs: 0 };
    const startMs = clip.start_time_ms + Math.round(trimStartOffset * 1000);
    const endMs = Math.max(
      startMs + 1000,
      clip.start_time_ms + Math.round((trimEndOffset > trimStartOffset ? trimEndOffset : clipDurationSec) * 1000)
    );
    return { startMs, endMs };
  };

  const trackVolumesPayload = () =>
    audioTracks.length > 0
      ? audioTracks.map(t => ({ index: t.index, volume: t.volume, muted: t.muted }))
      : undefined;

  const isTrimmed = trimStartOffset > 0 || (trimEndOffset > 0 && trimEndOffset < clipDurationSec - 0.1);

  const buildStudioOptions = (overrideVoice?: string) => {
    const { startMs, endMs } = effectiveTrimRangeMs();
    return {
      vertical_layout: verticalLayout,
      crop_x: cropX,
      caption_style: captionStyle,
      caption_segments: editedCaptions,
      voice_mod: overrideVoice ?? voicePreset,
      transition,
      playback_speed: playbackSpeed,
      track_volumes: trackVolumesPayload(),
      overlays: compSegments.map(s => s.source),
      trim_start_ms: isTrimmed ? startMs : undefined,
      trim_end_ms: isTrimmed ? endMs : undefined,
      music_path: musicPath.trim() || undefined,
      music_volume: musicPath.trim() ? musicVolume : undefined,
      auto_duck_music: autoDuckMusic,
      normalize_lufs: normalizeLufs,
      discord_fit: discordFit,
      watermark_text: watermarkText.trim() || undefined,
      watermark_pos: watermarkPos,
      meme_text: memeText.trim() || undefined,
      meme_text_start_s: memeText.trim() ? memeTextStartS : undefined,
    };
  };

  const updateCaptionText = (index: number, nextText: string) => {
    setEditedCaptions(prev => prev.map((seg, i) => (i === index ? { ...seg, text: nextText } : seg)));
    setCaptionsModified(true);
  };

  const addManualCaption = () => {
    if (!clip) return;
    const baseSec = Math.round(((clip.start_time_ms / 1000) + currentTime) * 10) / 10;
    setEditedCaptions(prev => [...prev, { start: baseSec, end: baseSec + 2.0, text: "" }]);
    setCaptionsModified(true);
  };

  const resetCaptions = () => {
    setEditedCaptions(originalCaptionSegments);
    setCaptionsModified(false);
    toast.info("Restored original Whisper captions");
  };

  const pickBackgroundMusic = async () => {
    try {
      const picked = await (await import("@tauri-apps/plugin-dialog")).open({
        multiple: false,
        filters: [{ name: "Music", extensions: ["mp3", "wav", "m4a", "ogg", "flac"] }],
      });
      if (typeof picked === "string" && picked) {
        setMusicPath(picked);
        const name = picked.split(/[/\\]/).pop() || "Music Track";
        toast.success(`Selected background music "${name}"`);
      }
    } catch (e) {
      toast.error(`Music selection failed: ${e}`);
    }
  };

  const applyBrandPreset = (presetId: string) => {
    setSelectedPresetId(presetId);
    const preset = brandPresets.find(p => p.id === presetId);
    if (!preset) return;
    setWatermarkText(preset.watermark_text || "");
    if (preset.watermark_pos) setWatermarkPos(preset.watermark_pos);
    if (preset.caption_style) setCaptionStyle(preset.caption_style);
    if (isVerticalLayout(preset.vertical_layout)) {
      setVerticalLayout(preset.vertical_layout);
      if (preset.vertical_layout !== "center") setFormat("9:16");
    }
    setNormalizeLufs(Boolean(preset.normalize_lufs));
    setAutoDuckMusic(Boolean(preset.auto_duck_music));
    setDiscordFit(Boolean(preset.discord_fit));
    toast.success(`Applied brand preset "${preset.name}"`);
  };

  const handleRenderPreview = async (overrideVoice?: string) => {
    if (!clip) return;
    setRenderingPreview(true);
    toast.info("Rendering real-time H.264 preview with your effects...");
    try {
      const { startMs, endMs } = effectiveTrimRangeMs();
      const result = await invoke<{ preview_path: string }>("render_clip_preview", {
        options: {
          video_path: clip.source_video,
          start_ms: startMs,
          end_ms: endMs,
          vertical_crop: format === "9:16",
          burn_captions: captionsOn,
          codec: "h264",
          quality: "original",
          ...buildStudioOptions(overrideVoice),
        },
      });
      if (result?.preview_path) {
        setCustomPreviewPath(result.preview_path);
        setViewMode("custom");
        toast.success("Effects preview ready");
      }
    } catch (e) {
      toast.error(`Preview failed: ${e}`);
    } finally {
      setRenderingPreview(false);
    }
  };

  const handleGenerateAiEdit = async () => {
    if (!clip || generatingAiEdit) return;
    setGeneratingAiEdit(true);
    toast.info("Rendering AI-recommended edit...");
    try {
      const res = await invoke<{ edited_clip_path: string }>("generate_ai_edit", { clipId: clip.id });
      if (res?.edited_clip_path) {
        setClip(prev => prev ? { ...prev, edited_clip_path: res.edited_clip_path } : prev);
        setViewMode("ai");
        toast.success("AI Edit ready");
      }
    } catch (e) {
      toast.error(`AI Edit failed: ${e}`);
    } finally {
      setGeneratingAiEdit(false);
    }
  };

  const handleExport = async () => {
    if (!clip?.source_video) return;
    try {
      const safeTitle = (clip.title ?? "clip").replace(/[^a-zA-Z0-9_-]+/g, "_");
      const outPath = await save({
        defaultPath: `${safeTitle}_export.mp4`,
        filters: [{ name: "Video", extensions: ["mp4"] }],
      });
      if (!outPath) return;
      setExporting(true);
      toast.info("Exporting clip via FFmpeg...");
      const { startMs, endMs } = effectiveTrimRangeMs();
      await invoke("export_clip", {
        videoPath: clip.source_video,
        startMs,
        endMs,
        outputPath: outPath,
        verticalCrop: format === "9:16",
        burnCaptions: captionsOn,
        extraOptions: {
          ...buildStudioOptions(),
          codec: exportCodec,
          quality: exportQuality,
        },
      });
      toast.success(`Exported to ${outPath}`);
    } catch (e) {
      toast.error(`Export failed: ${e}`);
    } finally {
      setExporting(false);
    }
  };

  const handleExportReadyPack = async () => {
    if (!clip || exportingPack) return;
    setExportingPack(true);
    toast.info("Exporting Ready-to-Post Pack (16:9 + 9:16 + peak thumbnail)...");
    try {
      const res = await invoke<ExportPackResult>("export_ready_pack", {
        clipId: clip.id,
        outputDir: null,
        presetId: selectedPresetId || null,
      });
      setLastExportPack(res);
      const packDir = res.pack_dir || res.folder_path || "";
      const captionStr = res.caption || res.caption_text || "";
      const copyBlob = captionStr || (res.hashtags || []).join(" ");
      if (copyBlob && navigator.clipboard?.writeText) {
        navigator.clipboard.writeText(copyBlob).catch(() => {});
      }
      toast.success(`Ready-to-Post Pack saved to ${packDir || "exports folder"} (caption copied)`);
    } catch (e) {
      toast.error(`Export Pack failed: ${e}`);
    } finally {
      setExportingPack(false);
    }
  };

  const handleSaveDraft = async () => {
    if (!clipId) return;
    try {
      const composition = JSON.stringify({
        format,
        verticalLayout,
        cropX,
        captionsOn,
        editedCaptions,
        trackSubject,
        voicePreset,
        captionStyle,
        transition,
        playbackSpeed,
        trimStartOffset,
        trimEndOffset,
        memeText,
        memeTextStartS,
        musicPath,
        musicVolume,
        autoDuckMusic,
        normalizeLufs,
        watermarkText,
        watermarkPos,
        discordFit,
        selectedPresetId,
        audioTracks: trackVolumesPayload(),
        moments,
        segments: compSegments,
      });
      await invoke("save_composition", { clipId, compositionJson: composition, recipeId: null });
      toast.success("Draft saved");
    } catch (e) {
      toast.error(`Save failed: ${e}`);
    }
  };

  const handleDiscard = () => navigate(-1);

  const handleVideoLoadedMetadata = () => {
    if (!clip || !videoRef.current) return;
    videoRef.current.playbackRate = playbackSpeed;
    if (!hasExtractedClip) {
      videoRef.current.currentTime = Math.max(0, clip.start_time_ms / 1000);
    } else if (trimStartOffset > 0 && viewMode === "original") {
      videoRef.current.currentTime = trimStartOffset;
    }
  };

  const handleVideoTimeUpdate = () => {
    const v = videoRef.current;
    if (!clip || !v) return;
    const t = hasExtractedClip ? v.currentTime : Math.max(0, v.currentTime - clip.start_time_ms / 1000);
    setCurrentTime(t);
    if (!hasExtractedClip) {
      const endSec = clip.end_time_ms / 1000;
      if (endSec > 0 && v.currentTime >= endSec) {
        v.pause();
        v.currentTime = Math.max(0, clip.start_time_ms / 1000);
      }
    } else if (viewMode === "original" && trimEndOffset > trimStartOffset && v.currentTime >= trimEndOffset) {
      v.pause();
      v.currentTime = trimStartOffset;
      syncTracksToVideo("pause");
    }
  };

  const togglePlay = () => {
    const v = videoRef.current;
    if (!v) return;
    if (v.paused) {
      if (viewMode === "original" && (v.currentTime < trimStartOffset || v.currentTime >= trimEndOffset)) {
        v.currentTime = trimStartOffset;
      }
      v.play().catch(() => {});
    } else {
      v.pause();
    }
  };

  const updateTrack = (index: number, patch: Partial<AudioTrackItem>) => {
    setAudioTracks(prev => prev.map(t => t.index === index ? { ...t, ...patch } : t));
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          {clip?.game_id && <Badge variant="outline" className="capitalize shrink-0">{clip.game_id}</Badge>}
          <h2 className="text-2xl font-bold tracking-tight truncate">
            {clip ? `Edit: ${clip.title ?? "Untitled Clip"}` : "Editor"}
          </h2>
        </div>
        <div className="flex gap-2 shrink-0">
          <Button variant="ghost" onClick={handleDiscard}>Back</Button>
          <Button variant="outline" onClick={handleSaveDraft}>Save Draft</Button>
          <Button onClick={handleExport} disabled={exporting || !clip}>
            {exporting ? "Exporting..." : "Export"}
          </Button>
        </div>
      </div>

      {!clipId && (
        <Card>
          <CardContent className="py-12 text-center text-muted-foreground">
            No clip selected. Go to the Clips tab and click a clip to open it here.
          </CardContent>
        </Card>
      )}

      {clipId && (
        <div className="grid grid-cols-[1fr_290px] gap-4">
          <div className="space-y-3">
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <div className="flex gap-1.5">
                <Button variant={format === "16:9" ? "default" : "outline"} size="sm" onClick={() => setFormat("16:9")}>Landscape</Button>
                <Button variant={format === "9:16" ? "default" : "outline"} size="sm" onClick={() => setFormat("9:16")}>Vertical</Button>
              </div>
              <div className="flex gap-1.5 items-center">
                <Button variant={viewMode === "original" ? "default" : "outline"} size="sm" className="text-xs" onClick={() => setViewMode("original")}>Original</Button>
                {clip?.edited_clip_path ? (
                  <Button variant={viewMode === "ai" ? "default" : "outline"} size="sm" className="text-xs" onClick={() => setViewMode("ai")}>AI Edit</Button>
                ) : (
                  <Button variant="outline" size="sm" className="text-xs" disabled={generatingAiEdit} onClick={handleGenerateAiEdit}>
                    {generatingAiEdit ? "Rendering..." : "Generate AI Edit"}
                  </Button>
                )}
                {customPreviewPath && (
                  <Button variant={viewMode === "custom" ? "default" : "outline"} size="sm" className="text-xs" onClick={() => setViewMode("custom")}>Custom Preview</Button>
                )}
              </div>
            </div>

            <Card>
              <CardContent className="pt-4 space-y-3">
                {videoSrc ? (
                  <div className="relative flex justify-center bg-black rounded-lg overflow-hidden">
                    <video
                      key={`${clip?.id ?? "v"}-${viewMode}-${videoSrc}`}
                      ref={videoRef}
                      src={videoSrc}
                      controls
                      muted={useLiveMultiTrackMixer}
                      onLoadedMetadata={handleVideoLoadedMetadata}
                      onTimeUpdate={handleVideoTimeUpdate}
                      onPlay={() => { setIsPlaying(true); syncTracksToVideo("play"); }}
                      onPause={() => { setIsPlaying(false); syncTracksToVideo("pause"); }}
                      onSeeked={() => syncTracksToVideo("seek")}
                      className="rounded-lg"
                      style={{
                        maxHeight: format === "16:9" ? 320 : 400,
                        aspectRatio: format === "16:9" ? "16/9" : "9/16",
                        objectFit: format === "9:16" && verticalLayout !== "blur_canvas" ? "cover" : "contain",
                        objectPosition: `${Math.round(cropX * 100)}% 50%`,
                        background: "#000",
                        width: format === "9:16" ? 225 : "100%",
                      }}
                    />
                    {memeText.trim() && viewMode === "original" && (
                      <div className="pointer-events-none absolute top-4 left-1/2 -translate-x-1/2 px-3 py-1 rounded bg-black/75 border border-yellow-400/70 text-yellow-300 font-black text-sm tracking-wider uppercase shadow-lg">
                        {memeText}
                      </div>
                    )}
                    {activeCaptionText && (
                      <div
                        data-testid="live-caption-overlay"
                        className="pointer-events-none absolute bottom-12 left-1/2 -translate-x-1/2 px-3 py-1 text-center max-w-[90%]"
                        style={
                          captionStyle === "bar"
                            ? { background: "rgba(0,0,0,0.75)", color: "#fff", fontSize: 16, fontWeight: 700, borderRadius: 4 }
                            : captionStyle === "karaoke"
                            ? { color: "#fde047", fontSize: 20, fontWeight: 800, textShadow: "0 2px 6px #000" }
                            : captionStyle === "hormozi"
                            ? { color: "#facc15", fontSize: 26, fontWeight: 900, textShadow: "0 3px 8px #000", letterSpacing: "0.04em" }
                            : { color: "#ffffff", fontSize: 19, fontWeight: 800, textShadow: "0 2px 6px #000" }
                        }
                      >
                        {activeCaptionText}
                      </div>
                    )}
                  </div>
                ) : (
                  <div className="aspect-video bg-muted rounded-lg flex items-center justify-center">
                    <span className="text-muted-foreground text-sm">No video loaded</span>
                  </div>
                )}

                {/* Real-Time Playback Controls */}
                <div className="flex items-center justify-between gap-3 flex-wrap text-xs">
                  <div className="flex items-center gap-2">
                    <Button size="sm" variant="outline" className="h-7 text-xs" onClick={togglePlay}>
                      {isPlaying ? "Pause" : "Play"}
                    </Button>
                    <span className="text-muted-foreground tabular-nums">
                      {currentTime.toFixed(1)}s / {clipDurationSec.toFixed(1)}s
                    </span>
                    {format === "9:16" && (
                      <Badge variant="secondary" className="text-[10px]">
                        {VERTICAL_LAYOUTS.find(l => l.id === verticalLayout)?.name}
                      </Badge>
                    )}
                  </div>
                  <div className="flex items-center gap-1.5">
                    <span className="text-muted-foreground">Speed:</span>
                    {SPEEDS.map(sp => (
                      <Button
                        key={sp}
                        size="sm"
                        variant={playbackSpeed === sp ? "default" : "ghost"}
                        className="h-6 px-1.5 text-[11px]"
                        onClick={() => setPlaybackSpeed(sp)}
                      >
                        {sp}x
                      </Button>
                    ))}
                  </div>
                </div>

                {format === "9:16" && verticalLayout !== "blur_canvas" && (
                  <div className="flex items-center gap-2 text-xs">
                    <span className="text-muted-foreground w-24">Crop Pan:</span>
                    <input
                      type="range"
                      min={0}
                      max={100}
                      value={Math.round(cropX * 100)}
                      onChange={e => setCropX(Number(e.target.value) / 100)}
                      className="flex-1"
                    />
                    <span className="w-10 text-right tabular-nums">{Math.round(cropX * 100)}%</span>
                  </div>
                )}
              </CardContent>
            </Card>

            {/* Real-Time Multi-Track Audio Mixer */}
            <Card>
              <CardHeader className="py-2 flex flex-row items-center justify-between">
                <CardTitle className="text-sm">
                  Audio Track Mixer {audioTracks.length > 1 ? `(${audioTracks.length} tracks detected)` : ""}
                </CardTitle>
                {useLiveMultiTrackMixer && (
                  <Badge variant="outline" className="text-[11px] text-green-400 border-green-500/40">
                    Live Multi-Track Sync
                  </Badge>
                )}
              </CardHeader>
              <CardContent className="space-y-2">
                {loadingTracks && <p className="text-xs text-muted-foreground">Scanning audio tracks from source recording...</p>}
                {!loadingTracks && audioTracks.length === 0 && (
                  <p className="text-xs text-muted-foreground">Single audio stream active.</p>
                )}
                {audioTracks.map(tr => (
                  <div key={tr.index} className="flex items-center gap-2 text-xs bg-muted/40 rounded px-2.5 py-1.5">
                    <Button
                      size="sm"
                      variant={tr.muted ? "destructive" : "outline"}
                      className="h-6 px-2 text-[11px] shrink-0"
                      onClick={() => updateTrack(tr.index, { muted: !tr.muted })}
                    >
                      {tr.muted ? "Muted" : "On"}
                    </Button>
                    <div className="w-36 shrink-0 truncate" title={`${tr.label} (${tr.mean_db} dB)`}>
                      <span className="font-medium">{tr.label}</span>
                      <span className="text-muted-foreground ml-1">({tr.mean_db} dB)</span>
                    </div>
                    <input
                      type="range"
                      aria-label={`${tr.label} volume`}
                      min={0}
                      max={300}
                      step={5}
                      value={Math.round(tr.volume * 100)}
                      onChange={e => {
                        const vol = Number(e.target.value) / 100;
                        updateTrack(tr.index, { volume: vol, muted: vol === 0 });
                      }}
                      className="flex-1"
                    />
                    <span className="w-11 text-right tabular-nums">{Math.round(tr.volume * 100)}%</span>
                  </div>
                ))}
              </CardContent>
            </Card>

            {/* Timeline with Multi-Color Semantic Key Moments & Trim Handles */}
            <Card>
              <CardHeader className="py-2 flex flex-row items-center justify-between">
                <CardTitle className="text-sm">Timeline</CardTitle>
                {isTrimmed && (
                  <Button
                    variant="ghost"
                    size="sm"
                    className="h-6 px-2 text-[11px]"
                    onClick={() => {
                      setTrimStartOffset(0);
                      setTrimEndOffset(Math.round(clipDurationSec * 10) / 10);
                    }}
                  >
                    Reset Trim
                  </Button>
                )}
              </CardHeader>
              <CardContent>
                <div className="space-y-2">
                  {clip && (
                    <div className="flex justify-between text-xs text-muted-foreground">
                      <span>{(clip.start_time_ms / 1000).toFixed(1)}s</span>
                      <span>
                        Kept: {Math.max(0.5, (trimEndOffset > trimStartOffset ? trimEndOffset : clipDurationSec) - trimStartOffset).toFixed(1)}s / {clipDurationSec.toFixed(1)}s
                      </span>
                      <span>{(clip.end_time_ms / 1000).toFixed(1)}s</span>
                    </div>
                  )}
                  <div className="relative h-8 bg-muted rounded overflow-hidden">
                    {/* Active kept trim window */}
                    <div
                      className="absolute inset-y-0 bg-primary/15 border-x-2 border-primary/70 pointer-events-none"
                      style={{
                        left: `${Math.min(100, Math.max(0, (trimStartOffset / clipDurationSec) * 100))}%`,
                        right: `${Math.min(100, Math.max(0, 100 - ((trimEndOffset > trimStartOffset ? trimEndOffset : clipDurationSec) / clipDurationSec) * 100))}%`,
                      }}
                    />
                    {moments.map((m, i) => {
                      const clipDur = clip ? Math.max(1, clip.end_time_ms - clip.start_time_ms) : 1;
                      const pos = clip ? ((m.timestamp_ms - clip.start_time_ms) / clipDur) * 100 : 0;
                      return (
                        <div
                          key={i}
                          className={`absolute top-2.5 w-2.5 h-2.5 rounded-full ${markerColor(m.type)} cursor-pointer ring-1 ring-black/40`}
                          style={{ left: `${Math.max(0, Math.min(97, pos))}%` }}
                          title={`${m.type}: ${m.label || m.type} @ ${(m.timestamp_ms / 1000).toFixed(1)}s`}
                          onClick={() => {
                            if (videoRef.current && clip) {
                              videoRef.current.currentTime = hasExtractedClip
                                ? Math.max(0, (m.timestamp_ms - clip.start_time_ms) / 1000)
                                : m.timestamp_ms / 1000;
                            }
                          }}
                        />
                      );
                    })}
                  </div>

                  {/* Start/End Trim Controls */}
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1 text-xs">
                    <div className="flex items-center gap-2">
                      <span className="text-muted-foreground shrink-0">Trim Start</span>
                      <input
                        type="range"
                        min={0}
                        max={Math.max(0.5, clipDurationSec - 1)}
                        step={0.5}
                        value={trimStartOffset}
                        onChange={e => {
                          const val = Number(e.target.value);
                          setTrimStartOffset(Math.min(val, Math.max(0, trimEndOffset - 1)));
                        }}
                        className="flex-1"
                      />
                      <input
                        type="number"
                        aria-label="Trim Start (s)"
                        min={0}
                        max={Math.max(0, trimEndOffset - 0.5)}
                        step={0.5}
                        value={trimStartOffset}
                        onChange={e => {
                          const val = Math.max(0, Number(e.target.value) || 0);
                          setTrimStartOffset(Math.min(val, Math.max(0, trimEndOffset - 0.5)));
                        }}
                        className="w-16 text-xs bg-muted border border-border rounded px-1.5 py-0.5 text-right tabular-nums"
                      />
                    </div>
                    <div className="flex items-center gap-2">
                      <span className="text-muted-foreground shrink-0">Trim End</span>
                      <input
                        type="range"
                        min={1}
                        max={clipDurationSec}
                        step={0.5}
                        value={trimEndOffset}
                        onChange={e => {
                          const val = Number(e.target.value);
                          setTrimEndOffset(Math.max(val, trimStartOffset + 1));
                        }}
                        className="flex-1"
                      />
                      <input
                        type="number"
                        aria-label="Trim End (s)"
                        min={Math.min(clipDurationSec, trimStartOffset + 0.5)}
                        max={clipDurationSec}
                        step={0.5}
                        value={trimEndOffset}
                        onChange={e => {
                          const val = Math.min(clipDurationSec, Number(e.target.value) || clipDurationSec);
                          setTrimEndOffset(Math.max(val, trimStartOffset + 0.5));
                        }}
                        className="w-16 text-xs bg-muted border border-border rounded px-1.5 py-0.5 text-right tabular-nums"
                      />
                    </div>
                  </div>

                  {moments.length === 0 ? (
                    <p className="text-xs text-muted-foreground">No key moments detected for this clip.</p>
                  ) : (
                    <p className="text-xs text-muted-foreground">
                      {moments.length} key moments (green=play/kill, red=death/fail, yellow=reaction, orange=audio peak, purple=motion, blue=scene)
                    </p>
                  )}
                </div>
              </CardContent>
            </Card>
          </div>

          {/* Right Sidebar: Effects, Audio, GIFs, Export */}
          <div className="space-y-3">
            <Tabs value={editorTab} onValueChange={setEditorTab}>
              <TabsList className="w-full">
                <TabsTrigger value="effects" className="flex-1 text-xs">Effects</TabsTrigger>
                <TabsTrigger value="audio" className="flex-1 text-xs">Audio</TabsTrigger>
                <TabsTrigger value="gifs" className="flex-1 text-xs">GIFs</TabsTrigger>
                <TabsTrigger value="export" className="flex-1 text-xs">Export</TabsTrigger>
              </TabsList>

              <TabsContent value="effects" className="space-y-3 mt-3">
                <div>
                  <label className="text-xs font-medium">9:16 Vertical Layout</label>
                  <select
                    aria-label="Vertical Layout"
                    className="w-full mt-1 text-xs bg-muted border border-border rounded px-2 py-1.5"
                    value={verticalLayout}
                    onChange={e => {
                      const next = e.target.value;
                      if (isVerticalLayout(next)) {
                        setVerticalLayout(next);
                        if (next !== "center") setFormat("9:16");
                      }
                    }}
                  >
                    {VERTICAL_LAYOUTS.map(l => (
                      <option key={l.id} value={l.id}>{l.name}</option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="text-xs font-medium">Voice Mod</label>
                  <select
                    aria-label="Voice Mod"
                    className="w-full mt-1 text-xs bg-muted border border-border rounded px-2 py-1.5"
                    value={voicePreset}
                    onChange={e => setVoicePreset(e.target.value)}
                  >
                    {VOICE_PRESETS.map(v => <option key={v.id} value={v.id}>{v.name}</option>)}
                  </select>
                  {voicePreset !== "none" && (
                    <Button
                      variant="outline"
                      size="sm"
                      className="text-xs mt-1.5 w-full"
                      disabled={renderingPreview}
                      onClick={() => handleRenderPreview(voicePreset)}
                    >
                      {renderingPreview ? "Rendering..." : "Preview Voice Mod"}
                    </Button>
                  )}
                </div>

                <div className="space-y-1.5">
                  <label className="text-xs font-medium">Captions</label>
                  <div className="flex items-center justify-between mt-1">
                    <span className="text-xs text-muted-foreground">Burn-in captions</span>
                    <Switch checked={captionsOn} onCheckedChange={setCaptionsOn} />
                  </div>
                  {captionsOn && (
                    <>
                      <select
                        aria-label="Caption Style"
                        className="w-full mt-1 text-xs bg-muted border border-border rounded px-2 py-1.5"
                        value={captionStyle}
                        onChange={e => setCaptionStyle(e.target.value)}
                      >
                        {CAPTION_STYLES.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
                      </select>

                      {/* Click-to-Fix Inline Captions Editor */}
                      <div className="rounded-md bg-muted/40 border border-border/60 p-2 space-y-1.5">
                        <div className="flex items-center justify-between">
                          <span className="text-[11px] font-medium">
                            Click-to-Fix Captions ({editedCaptions.length})
                          </span>
                          <div className="flex gap-1">
                            {captionsModified && (
                              <Button variant="ghost" size="sm" className="h-5 px-1.5 text-[10px]" onClick={resetCaptions}>
                                Reset
                              </Button>
                            )}
                            <Button variant="ghost" size="sm" className="h-5 px-1.5 text-[10px]" onClick={addManualCaption}>
                              + Line
                            </Button>
                          </div>
                        </div>
                        {editedCaptions.length === 0 ? (
                          <p className="text-[11px] text-muted-foreground">
                            No Whisper transcript segments detected. Click &quot;+ Line&quot; to add manual captions.
                          </p>
                        ) : (
                          <div className="space-y-1 max-h-36 overflow-y-auto pr-0.5">
                            {editedCaptions.map((seg, idx) => {
                              const relStart = clip ? Math.max(0, seg.start - clip.start_time_ms / 1000) : seg.start;
                              return (
                                <div key={`${idx}-${seg.start}`} className="flex items-center gap-1">
                                  <button
                                    type="button"
                                    className="text-[10px] font-mono text-muted-foreground hover:text-foreground shrink-0 px-1 py-0.5 rounded bg-background/70 border border-border/50"
                                    title="Seek video to caption"
                                    onClick={() => {
                                      if (videoRef.current) {
                                        videoRef.current.currentTime = hasExtractedClip ? relStart : seg.start;
                                      }
                                    }}
                                  >
                                    {relStart.toFixed(1)}s
                                  </button>
                                  <input
                                    type="text"
                                    aria-label={`Caption segment ${idx + 1}`}
                                    className="flex-1 min-w-0 text-[11px] bg-background border border-border rounded px-1.5 py-0.5"
                                    value={seg.text}
                                    onChange={e => updateCaptionText(idx, e.target.value)}
                                  />
                                </div>
                              );
                            })}
                          </div>
                        )}
                        {editedCaptions.length > 0 && (
                          <Button
                            variant="outline"
                            size="sm"
                            className="w-full h-6 text-[11px]"
                            disabled={renderingPreview || !clip}
                            onClick={() => handleRenderPreview()}
                          >
                            {renderingPreview ? "Re-rendering..." : "Re-render Captions"}
                          </Button>
                        )}
                      </div>
                    </>
                  )}
                </div>

                <div>
                  <label className="text-xs font-medium">Transitions</label>
                  <select
                    aria-label="Transitions"
                    className="w-full mt-1 text-xs bg-muted border border-border rounded px-2 py-1.5"
                    value={transition}
                    onChange={e => setTransition(e.target.value)}
                  >
                    {TRANSITIONS.map(t => <option key={t.id} value={t.id}>{t.name}</option>)}
                  </select>
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-xs">Track subject (9:16)</span>
                  <Switch checked={trackSubject} onCheckedChange={(v) => { setTrackSubject(v); if (v) setFormat("9:16"); }} />
                </div>
                <Separator />
                <Button
                  className="w-full text-xs"
                  variant="secondary"
                  disabled={renderingPreview || !clip}
                  onClick={() => handleRenderPreview()}
                >
                  {renderingPreview ? "Rendering Preview..." : "Apply & Render Preview"}
                </Button>
              </TabsContent>

              <TabsContent value="audio" className="space-y-3 mt-3">
                <AudioBrowser
                  onAdd={addToComposition}
                  localSfx={nativeAssets?.local_sfx ?? []}
                  sfxDir={nativeAssets?.sfx_dir ?? ""}
                />

                <Separator />

                {/* Background Music Auto-Ducking & -14 LUFS Mastering */}
                <div className="space-y-2 rounded-md bg-muted/40 border border-border/60 p-2.5">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-medium">Background Music &amp; Mastering</span>
                    {nativeAssets?.music_dir && (
                      <Button
                        variant="ghost"
                        size="sm"
                        className="h-5 px-1.5 text-[10px]"
                        onClick={() => invoke("shell_open", { path: nativeAssets.music_dir }).catch(() => {})}
                      >
                        Music Folder
                      </Button>
                    )}
                  </div>

                  <div className="space-y-1.5">
                    <select
                      aria-label="Background Music Track"
                      className="w-full text-xs bg-background border border-border rounded px-2 py-1"
                      value={musicPath}
                      onChange={e => setMusicPath(e.target.value)}
                    >
                      <option value="">No background music</option>
                      {(nativeAssets?.local_music ?? []).map(m => (
                        <option key={m.path} value={m.path}>{m.name}</option>
                      ))}
                      {musicPath && !(nativeAssets?.local_music ?? []).some(m => m.path === musicPath) && (
                        <option value={musicPath}>{musicPath.split(/[/\\]/).pop() || "Custom Music"}</option>
                      )}
                    </select>
                    <div className="flex gap-1">
                      <Button variant="outline" size="sm" className="flex-1 text-xs h-7" onClick={pickBackgroundMusic}>
                        Browse Music...
                      </Button>
                      {musicPath && (
                        <Button variant="ghost" size="sm" className="text-xs h-7 px-2" onClick={() => setMusicPath("")}>
                          Clear
                        </Button>
                      )}
                    </div>
                  </div>

                  <div className="space-y-1">
                    <div className="flex items-center justify-between text-[11px]">
                      <span className="text-muted-foreground">Music Volume</span>
                      <span className="tabular-nums">{Math.round(musicVolume * 100)}%</span>
                    </div>
                    <input
                      type="range"
                      aria-label="Music Level (%)"
                      min={0}
                      max={100}
                      step={5}
                      value={Math.round(musicVolume * 100)}
                      onChange={e => setMusicVolume(Number(e.target.value) / 100)}
                      className="w-full"
                    />
                  </div>

                  <div className="flex items-center justify-between gap-2 pt-0.5">
                    <span className="text-[11px] text-muted-foreground">Auto-Duck Music (-12 dB on speech)</span>
                    <Switch
                      aria-label="Auto-Duck Music"
                      checked={autoDuckMusic}
                      onCheckedChange={setAutoDuckMusic}
                    />
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[11px] text-muted-foreground">Normalize to -14 LUFS</span>
                    <Switch
                      aria-label="Normalize -14 LUFS"
                      checked={normalizeLufs}
                      onCheckedChange={setNormalizeLufs}
                    />
                  </div>
                </div>

                {compSegments.length > 0 && (
                  <div className="space-y-1.5 pt-2 border-t border-border">
                    <div className="flex items-center justify-between">
                      <span className="text-[11px] font-medium">Added Overlays & Audio ({compSegments.length})</span>
                      <Button variant="secondary" size="sm" className="text-[11px] h-6 px-2" disabled={renderingPreview} onClick={() => handleRenderPreview()}>
                        {renderingPreview ? "Rendering..." : "Render Mix"}
                      </Button>
                    </div>
                    {compSegments.map(seg => (
                      <div key={seg.id} className="flex items-center justify-between bg-muted/50 rounded px-2 py-1 text-[11px]">
                        <span className="truncate">{seg.source.type}: {"name" in seg.source ? seg.source.name : ("giphy_id" in seg.source ? seg.source.giphy_id : ("content" in seg.source ? seg.source.content : seg.id))}</span>
                        <Button variant="ghost" size="sm" className="h-5 px-1 text-[11px]" onClick={() => setCompSegments(prev => prev.filter(x => x.id !== seg.id))}>Remove</Button>
                      </div>
                    ))}
                  </div>
                )}
              </TabsContent>

              <TabsContent value="gifs" className="space-y-3 mt-3">
                <GiphyBrowser
                  onAdd={addToComposition}
                  nativeAssets={nativeAssets}
                  memeText={memeText}
                  memeTextStartS={memeTextStartS}
                  onMemeTextChange={setMemeText}
                  onMemeTextStartChange={setMemeTextStartS}
                />
                {compSegments.length > 0 && (
                  <div className="space-y-1.5 pt-2 border-t border-border">
                    <div className="flex items-center justify-between">
                      <span className="text-[11px] font-medium">Added Overlays & Audio ({compSegments.length})</span>
                      <Button variant="secondary" size="sm" className="text-[11px] h-6 px-2" disabled={renderingPreview} onClick={() => handleRenderPreview()}>
                        {renderingPreview ? "Rendering..." : "Render Overlays"}
                      </Button>
                    </div>
                    {compSegments.map(seg => (
                      <div key={seg.id} className="flex items-center justify-between bg-muted/50 rounded px-2 py-1 text-[11px]">
                        <span className="truncate">{seg.source.type}: {"name" in seg.source ? seg.source.name : ("giphy_id" in seg.source ? seg.source.giphy_id : ("content" in seg.source ? seg.source.content : seg.id))}</span>
                        <Button variant="ghost" size="sm" className="h-5 px-1 text-[11px]" onClick={() => setCompSegments(prev => prev.filter(x => x.id !== seg.id))}>Remove</Button>
                      </div>
                    ))}
                  </div>
                )}
              </TabsContent>

              <TabsContent value="export" className="space-y-3 mt-3">
                {/* Creator Brand Kit Preset */}
                <div>
                  <label className="text-xs font-medium">Apply Brand Preset</label>
                  <select
                    aria-label="Brand Preset"
                    className="w-full mt-1 text-xs bg-muted border border-border rounded px-2 py-1.5"
                    value={selectedPresetId}
                    onChange={e => applyBrandPreset(e.target.value)}
                  >
                    <option value="">Custom Settings</option>
                    {brandPresets.map(p => (
                      <option key={p.id} value={p.id}>{p.name}</option>
                    ))}
                  </select>
                </div>

                {/* Watermark Text & Position */}
                <div className="space-y-1.5">
                  <label className="text-xs font-medium">Creator Watermark</label>
                  <input
                    type="text"
                    aria-label="Watermark Text"
                    className="w-full text-xs bg-muted border border-border rounded px-2 py-1.5"
                    placeholder="@YourHandle"
                    value={watermarkText}
                    onChange={e => setWatermarkText(e.target.value)}
                  />
                  <select
                    aria-label="Watermark Position"
                    className="w-full text-xs bg-muted border border-border rounded px-2 py-1"
                    value={watermarkPos}
                    onChange={e => setWatermarkPos(e.target.value)}
                  >
                    {WATERMARK_POSITIONS.map(pos => (
                      <option key={pos.id} value={pos.id}>{pos.name}</option>
                    ))}
                  </select>
                </div>

                {/* Discord Auto-Fit Toggle */}
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs text-muted-foreground">Fit for Discord (&lt; 9.5 MB)</span>
                  <Switch
                    aria-label="Discord Auto-Fit"
                    checked={discordFit}
                    onCheckedChange={setDiscordFit}
                  />
                </div>

                <Separator />

                <div>
                  <label className="text-xs font-medium">Format</label>
                  <select
                    aria-label="Export Format"
                    className="w-full mt-1 text-xs bg-muted border border-border rounded px-2 py-1.5"
                    value={exportCodec}
                    onChange={e => setExportCodec(e.target.value as "h264" | "hevc")}
                  >
                    <option value="h264">MP4 (H.264)</option>
                    <option value="hevc">MP4 (HEVC)</option>
                  </select>
                </div>
                <div>
                  <label className="text-xs font-medium">Quality</label>
                  <select
                    aria-label="Export Quality"
                    className="w-full mt-1 text-xs bg-muted border border-border rounded px-2 py-1.5"
                    value={exportQuality}
                    onChange={e => setExportQuality(e.target.value as "original" | "1080p" | "4k")}
                  >
                    <option value="original">Original Resolution (High)</option>
                    <option value="1080p">High (1080p)</option>
                    <option value="4k">Ultra (4K)</option>
                  </select>
                </div>
                <Separator />
                <div className="text-xs font-medium">Quick Export</div>
                <div className="flex flex-wrap gap-1">
                  {["TikTok", "YouTube Shorts", "Reels", "X"].map(p => (
                    <Badge key={p} variant="outline" className="text-xs cursor-pointer hover:bg-muted" onClick={() => {
                      if (p === "TikTok" || p === "YouTube Shorts" || p === "Reels") setFormat("9:16");
                      else setFormat("16:9");
                      toast.info(`Format set for ${p}`);
                    }}>{p}</Badge>
                  ))}
                </div>

                <Separator />

                {/* Ready-to-Post Native Export Pack (Zero-Key) */}
                <div className="space-y-2 rounded-md bg-muted/40 border border-border/60 p-2.5">
                  <div className="text-xs font-medium">Ready-to-Post Pack (Zero-Key)</div>
                  <p className="text-[11px] text-muted-foreground">
                    Exports 16:9 + 9:16 MP4 + peak-frame thumbnail .jpg and copies caption &amp; hashtags.
                  </p>
                  <Button
                    size="sm"
                    variant="secondary"
                    className="w-full text-xs"
                    disabled={exportingPack || !clip}
                    onClick={handleExportReadyPack}
                  >
                    {exportingPack ? "Packaging..." : "Export Ready-to-Post Pack"}
                  </Button>
                  {lastExportPack && (
                    <div className="space-y-1 pt-1 text-[11px]">
                      <p
                        className="font-mono text-[10px] text-muted-foreground truncate"
                        title={lastExportPack.pack_dir || lastExportPack.folder_path || ""}
                      >
                        {lastExportPack.pack_dir || lastExportPack.folder_path || "Pack exported"}
                      </p>
                      <div className="flex gap-1">
                        <Button
                          variant="outline"
                          size="sm"
                          className="flex-1 h-6 text-[11px]"
                          onClick={() => {
                            const dir = lastExportPack.pack_dir || lastExportPack.folder_path;
                            if (dir) invoke("shell_open", { path: dir }).catch(() => {});
                          }}
                        >
                          Open Folder
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="flex-1 h-6 text-[11px]"
                          onClick={() => {
                            const txt = lastExportPack.caption || [lastExportPack.caption_text, (lastExportPack.hashtags || []).join(" ")].filter(Boolean).join("\n\n");
                            navigator.clipboard?.writeText(txt).then(() => toast.success("Copied caption & hashtags")).catch(() => {});
                          }}
                        >
                          Copy Caption
                        </Button>
                      </div>
                    </div>
                  )}
                </div>
              </TabsContent>
            </Tabs>
          </div>
        </div>
      )}
    </div>
  );
}
