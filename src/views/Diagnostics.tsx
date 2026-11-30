import { useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { toast } from "sonner";
import { useInvoke } from "@/hooks/useInvoke";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import type { HardwareInfo, ProcessInfo, JavaInstallation, BloatwareReport } from "@/types";

export function Diagnostics() {
  const hw = useInvoke<HardwareInfo>("get_hardware_info");
  const procs = useInvoke<ProcessInfo[]>("get_process_info");
  const java = useInvoke<JavaInstallation[]>("detect_java");
  const [hasScanned, setHasScanned] = useState(false);
  const [ignoredOnce, setIgnoredOnce] = useState<Set<string>>(new Set());
  const [bloatware, setBloatware] = useState<BloatwareReport | null>(null);
  const [bloatwareScanning, setBloatwareScanning] = useState(false);

  const runScan = async () => {
    setHasScanned(true);
    await Promise.all([hw.execute(), procs.execute(), java.execute()]);
  };

  const ramPercent = hw.data
    ? Math.round((hw.data.ram_used_mb / hw.data.ram_total_mb) * 100)
    : 0;

  const ignoreProcess = async (name: string) => {
    try {
      await invoke("add_ignore_rule", {
        ruleType: "process",
        pattern: name,
        reason: "Ignored from diagnostics",
      });
      setIgnoredOnce(prev => new Set(prev).add(name));
      toast.success(`"${name}" added to ignore rules`);
    } catch (err) {
      toast.error(String(err));
    }
  };

  const scanBloatware = async () => {
    setBloatwareScanning(true);
    try {
      const report = await invoke<BloatwareReport>("scan_bloatware");
      setBloatware(report);
    } catch (err) {
      toast.error(`Bloatware scan failed: ${err}`);
    } finally {
      setBloatwareScanning(false);
    }
  };

  if (!hasScanned) {
    return (
      <div className="space-y-6">
        <div className="flex items-center justify-between">
          <h1 className="text-2xl font-bold tracking-tight">Diagnostics</h1>
        </div>
        <div className="flex flex-col items-center justify-center h-80 text-muted-foreground space-y-4">
          <span className="text-5xl">{"\u2699"}</span>
          <p className="text-sm">Run a full system scan to view hardware, processes, and Java installations.</p>
          <Button size="lg" onClick={runScan}>Run Scan</Button>
        </div>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-bold tracking-tight">Diagnostics</h1>
        <Button onClick={runScan} disabled={hw.loading || procs.loading || java.loading}>
          {hw.loading || procs.loading || java.loading ? "Scanning..." : "Refresh"}
        </Button>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        {/* Hardware */}
        <Card>
          <CardHeader>
            <CardTitle>Hardware</CardTitle>
          </CardHeader>
          <CardContent>
            {hw.loading ? (
              <div className="space-y-2">
                {Array.from({ length: 6 }).map((_, i) => (
                  <div key={i} className="h-4 animate-pulse rounded bg-muted" />
                ))}
              </div>
            ) : hw.data ? (
              <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
                <dt className="text-muted-foreground">Hostname</dt>
                <dd>{hw.data.hostname}</dd>
                <dt className="text-muted-foreground">OS</dt>
                <dd>{hw.data.os_name} {hw.data.os_version}</dd>
                <dt className="text-muted-foreground">CPU</dt>
                <dd>{hw.data.cpu_model}</dd>
                <dt className="text-muted-foreground">Cores / Threads</dt>
                <dd>{hw.data.cpu_cores} / {hw.data.cpu_threads}</dd>
                <dt className="text-muted-foreground">CPU Usage</dt>
                <dd className="space-y-1">
                  <Progress value={Math.min(hw.data.cpu_usage_percent, 100)} />
                  <span className="text-xs text-muted-foreground">{hw.data.cpu_usage_percent.toFixed(1)}%</span>
                </dd>
                <dt className="text-muted-foreground">RAM</dt>
                <dd className="space-y-1">
                  <Progress value={ramPercent} />
                  <span className="text-xs text-muted-foreground">{hw.data.ram_used_mb} / {hw.data.ram_total_mb} MB ({ramPercent}%)</span>
                </dd>
                <dt className="text-muted-foreground">Available RAM</dt>
                <dd>{hw.data.ram_available_mb} MB</dd>
                <dt className="text-muted-foreground">GPU</dt>
                <dd>{hw.data.gpu_model}</dd>
                {hw.data.gpu_vram_mb > 0 && (
                  <>
                    <dt className="text-muted-foreground">VRAM</dt>
                    <dd>{hw.data.gpu_vram_mb} MB</dd>
                  </>
                )}
                {hw.data.gpu_driver_version && (
                  <>
                    <dt className="text-muted-foreground">GPU Driver</dt>
                    <dd>{hw.data.gpu_driver_version}</dd>
                  </>
                )}
                {hw.data.cpu_freq_mhz > 0 && (
                  <>
                    <dt className="text-muted-foreground">CPU Frequency</dt>
                    <dd>{(hw.data.cpu_freq_mhz / 1000).toFixed(2)} GHz</dd>
                  </>
                )}
                {hw.data.display_refresh_hz > 0 && (
                  <>
                    <dt className="text-muted-foreground">Display Refresh</dt>
                    <dd>{hw.data.display_refresh_hz} Hz</dd>
                  </>
                )}
              </dl>
            ) : hw.error ? (
              <p className="text-sm text-destructive">{hw.error}</p>
            ) : null}
          </CardContent>
        </Card>

        {/* Java Installations */}
        <Card>
          <CardHeader>
            <CardTitle>Java Installations</CardTitle>
          </CardHeader>
          <CardContent>
            {java.loading ? (
              <div className="space-y-2">
                {Array.from({ length: 3 }).map((_, i) => (
                  <div key={i} className="h-4 animate-pulse rounded bg-muted" />
                ))}
              </div>
            ) : java.data && java.data.length > 0 ? (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Version</TableHead>
                    <TableHead>Vendor</TableHead>
                    <TableHead>64-bit</TableHead>
                    <TableHead>Path</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {java.data.map((j, i) => (
                    <TableRow key={i}>
                      <TableCell>{j.version ?? "Unknown"}</TableCell>
                      <TableCell>{j.vendor ?? "Unknown"}</TableCell>
                      <TableCell>{j.is_64bit ? "Yes" : "No"}</TableCell>
                      <TableCell className="font-mono text-xs max-w-[200px] truncate">{j.path}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            ) : (
              <p className="text-sm text-muted-foreground">No Java installations found</p>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Disks */}
      {hw.data && hw.data.disks.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>Disks</CardTitle>
          </CardHeader>
          <CardContent>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Name</TableHead>
                  <TableHead>Mount</TableHead>
                  <TableHead>Type</TableHead>
                  <TableHead>Total (GB)</TableHead>
                  <TableHead>Free (GB)</TableHead>
                  <TableHead>Used</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {hw.data.disks.map((d, i) => {
                  const usedPercent = d.total_gb > 0 ? Math.round(((d.total_gb - d.free_gb) / d.total_gb) * 100) : 0;
                  return (
                    <TableRow key={i}>
                      <TableCell>{d.name || "-"}</TableCell>
                      <TableCell className="font-mono text-xs">{d.mount_point}</TableCell>
                      <TableCell>
                        <Badge variant={d.storage_type === "SSD" ? "default" : d.storage_type === "HDD" ? "secondary" : "outline"}>
                          {d.storage_type}
                        </Badge>
                      </TableCell>
                      <TableCell>{d.total_gb.toFixed(1)}</TableCell>
                      <TableCell className={d.free_gb < 10 ? "text-warning" : ""}>
                        {d.free_gb.toFixed(1)}
                      </TableCell>
                      <TableCell className="w-40">
                        <div className="flex items-center gap-2">
                          <Progress value={usedPercent} />
                          <span className="text-xs text-muted-foreground w-10">{usedPercent}%</span>
                        </div>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      )}

      {/* Windows Gaming Settings */}
      {hw.data?.windows_gaming && (
        <Card>
          <CardHeader>
            <CardTitle>Windows Gaming Settings</CardTitle>
          </CardHeader>
          <CardContent>
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
              <dt className="text-muted-foreground">Game Mode</dt>
              <dd>
                <Badge variant={hw.data.windows_gaming.game_mode_enabled === true ? "default" : "secondary"}>
                  {hw.data.windows_gaming.game_mode_enabled === true ? "Enabled" : hw.data.windows_gaming.game_mode_enabled === false ? "Disabled" : "Unknown"}
                </Badge>
              </dd>
              <dt className="text-muted-foreground">Hardware-Accelerated GPU Scheduling</dt>
              <dd>
                <Badge variant={hw.data.windows_gaming.hardware_accelerated_gpu_scheduling === true ? "default" : "secondary"}>
                  {hw.data.windows_gaming.hardware_accelerated_gpu_scheduling === true ? "Enabled" : hw.data.windows_gaming.hardware_accelerated_gpu_scheduling === false ? "Disabled" : "Unknown"}
                </Badge>
              </dd>
              <dt className="text-muted-foreground">Variable Refresh Rate</dt>
              <dd>
                <Badge variant={hw.data.windows_gaming.variable_refresh_rate === true ? "default" : "secondary"}>
                  {hw.data.windows_gaming.variable_refresh_rate === true ? "Enabled" : hw.data.windows_gaming.variable_refresh_rate === false ? "Disabled" : "Unknown"}
                </Badge>
              </dd>
            </dl>
          </CardContent>
        </Card>
      )}

      {/* Processes */}
      <Card>
        <CardHeader>
          <CardTitle>
            Processes
            {procs.data && (
              <span className="text-muted-foreground font-normal ml-2">
                ({procs.data.filter(p => !ignoredOnce.has(p.name)).length})
              </span>
            )}
          </CardTitle>
        </CardHeader>
        <CardContent>
          {procs.loading ? (
            <div className="space-y-2">
              {Array.from({ length: 5 }).map((_, i) => (
                <div key={i} className="h-4 animate-pulse rounded bg-muted" />
              ))}
            </div>
          ) : procs.data ? (() => {
            const filteredProcs = procs.data.filter(p => !ignoredOnce.has(p.name));
            return (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Name</TableHead>
                    <TableHead>PID</TableHead>
                    <TableHead>CPU %</TableHead>
                    <TableHead>RAM (MB)</TableHead>
                    <TableHead>Category</TableHead>
                    <TableHead>Status</TableHead>
                    <TableHead>Actions</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filteredProcs.map((p) => (
                    <TableRow key={p.pid}>
                      <TableCell className="font-mono text-xs">{p.name}</TableCell>
                      <TableCell>{p.pid}</TableCell>
                      <TableCell className={p.cpu_percent > 15 ? "text-warning" : ""}>
                        {p.cpu_percent.toFixed(1)}
                      </TableCell>
                      <TableCell className={p.ram_mb > 1000 ? "text-warning" : ""}>
                        {p.ram_mb.toFixed(0)}
                      </TableCell>
                      <TableCell>{p.category}</TableCell>
                      <TableCell>
                        <Badge variant={p.is_resource_hog ? "destructive" : "secondary"}>
                          {p.is_resource_hog ? "hog" : "ok"}
                        </Badge>
                      </TableCell>
                      <TableCell className="space-x-1">
                        <Button
                          variant="outline"
                          size="xs"
                          onClick={() => {
                            setIgnoredOnce(prev => new Set(prev).add(p.name));
                          }}
                        >
                          Ignore Once
                        </Button>
                        <Button
                          variant="ghost"
                          size="xs"
                          onClick={() => ignoreProcess(p.name)}
                        >
                          Always Ignore
                        </Button>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            );
          })(          ) : procs.error ? (
            <p className="text-sm text-destructive">{procs.error}</p>
          ) : null}
        </CardContent>
      </Card>

      {/* System Cleanup */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between space-y-0">
          <CardTitle>System Cleanup</CardTitle>
          <Button onClick={scanBloatware} disabled={bloatwareScanning}>
            {bloatwareScanning ? "Scanning..." : "Scan"}
          </Button>
        </CardHeader>
        <CardContent>
          {bloatware ? (
            <div className="space-y-4">
              <div className="flex items-center gap-4 text-sm">
                <span className="text-muted-foreground">Total temp file size:</span>
                <Badge variant="secondary">{bloatware.total_temp_size_mb.toFixed(1)} MB</Badge>
              </div>

              {bloatware.temp_files.length > 0 && (
                <div>
                  <h4 className="text-sm font-medium mb-2">Temp Files</h4>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Path</TableHead>
                        <TableHead>Category</TableHead>
                        <TableHead className="text-right">Size (MB)</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {[...bloatware.temp_files]
                        .sort((a, b) => b.size_mb - a.size_mb)
                        .slice(0, 30)
                        .map((f, i) => (
                          <TableRow key={i}>
                            <TableCell className="font-mono text-xs max-w-[300px] truncate">{f.path}</TableCell>
                            <TableCell>{f.category}</TableCell>
                            <TableCell className="text-right">{f.size_mb.toFixed(1)}</TableCell>
                          </TableRow>
                        ))}
                    </TableBody>
                  </Table>
                  {bloatware.temp_files.length > 30 && (
                    <p className="text-xs text-muted-foreground text-center mt-2">
                      ...and {bloatware.temp_files.length - 30} more
                    </p>
                  )}
                </div>
              )}

              {bloatware.cleanup_recommendations.length > 0 && (
                <div>
                  <h4 className="text-sm font-medium mb-2">Cleanup Recommendations</h4>
                  <div className="space-y-2">
                    {bloatware.cleanup_recommendations.map((rec, i) => (
                      <div key={i} className="rounded-lg border border-border p-3 space-y-1">
                        <div className="flex items-center gap-2">
                          <span className="text-sm font-medium">{rec.title}</span>
                          {rec.safe && <Badge variant="secondary">safe</Badge>}
                          {!rec.safe && <Badge variant="destructive">caution</Badge>}
                        </div>
                        <p className="text-xs text-muted-foreground">{rec.description}</p>
                        <p className="text-xs text-muted-foreground">
                          Estimated savings: {rec.estimated_size_mb.toFixed(0)} MB
                        </p>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {bloatware.startup_programs.length > 0 && (
                <div>
                  <h4 className="text-sm font-medium mb-2">Startup Programs</h4>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Name</TableHead>
                        <TableHead>Source</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {bloatware.startup_programs.map((p, i) => (
                        <TableRow key={i}>
                          <TableCell className="font-medium text-sm">{p.name}</TableCell>
                          <TableCell className="text-muted-foreground text-xs">{p.source}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              )}

              <Button
                variant="outline"
                onClick={() => invoke("shell_open", { path: "cleanmgr" }).catch(() => toast.error("Failed to open Disk Cleanup"))}
              >
                Open Disk Cleanup
              </Button>
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">
              Click "Scan" to detect temp files, bloatware, and startup programs.
            </p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
