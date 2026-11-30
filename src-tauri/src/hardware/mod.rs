use serde::Serialize;
use sysinfo::{Disks, System};

#[derive(Debug, Clone, Serialize)]
pub struct HardwareInfo {
    pub cpu_model: String,
    pub cpu_cores: u32,
    pub cpu_threads: u32,
    pub cpu_usage_percent: f32,
    pub cpu_freq_mhz: u64,
    pub ram_total_mb: u64,
    pub ram_used_mb: u64,
    pub ram_available_mb: u64,
    pub gpu_model: String,
    pub gpu_vram_mb: u64,
    pub gpu_driver_version: String,
    pub disks: Vec<DiskInfo>,
    pub os_name: String,
    pub os_version: String,
    pub hostname: String,
    pub display_refresh_hz: u32,
    pub windows_gaming: Option<WindowsGamingSettings>,
}

#[derive(Debug, Clone, Serialize)]
pub struct WindowsGamingSettings {
    pub game_mode_enabled: Option<bool>,
    pub hardware_accelerated_gpu_scheduling: Option<bool>,
    pub variable_refresh_rate: Option<bool>,
}

#[derive(Debug, Clone, Serialize)]
pub struct DiskInfo {
    pub name: String,
    pub mount_point: String,
    pub total_gb: f64,
    pub free_gb: f64,
    pub is_removable: bool,
    pub storage_type: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct ProcessInfo {
    pub name: String,
    pub pid: u32,
    pub cpu_percent: f32,
    pub ram_mb: f64,
    pub category: String,
    pub is_resource_hog: bool,
    pub recommendation: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct TelemetrySample {
    pub timestamp: String,
    pub cpu_percent: f32,
    pub ram_used_mb: u64,
    pub ram_available_mb: u64,
    pub top_processes: Vec<ProcessSnapshot>,
}

#[derive(Debug, Clone, Serialize)]
pub struct ProcessSnapshot {
    pub name: String,
    pub pid: u32,
    pub cpu_percent: f32,
    pub ram_mb: f64,
}

#[derive(Debug, Clone, Serialize)]
pub struct SelfMetrics {
    pub cpu_percent: f32,
    pub ram_mb: f64,
}

const RESOURCE_HOG_SIGNATURES: &[(&str, &str, &str)] = &[
    ("chrome", "Browser — high RAM usage", "Consider closing unused tabs"),
    ("firefox", "Browser — high RAM usage", "Consider closing unused tabs"),
    ("msedge", "Browser — high RAM usage", "Consider closing unused tabs"),
    ("obs64", "Streaming/Recording — GPU/CPU overhead", "Pause recording if not needed"),
    ("obs", "Streaming/Recording — GPU/CPU overhead", "Pause recording if not needed"),
    ("discord", "Communication — potential GPU overhead if screen sharing", "Disable screen sharing during gameplay"),
    ("onedrive", "Cloud sync — disk contention", "Pause sync during gameplay"),
    ("dropbox", "Cloud sync — disk contention", "Pause sync during gameplay"),
    ("steam", "Game platform — potential download/update activity", "Pause downloads"),
    ("steamwebhelper", "Steam browser — RAM usage", "Close Steam browser tabs"),
    ("corsair", "RGB software — CPU polling", "Close during gameplay"),
    ("icue", "RGB software — CPU polling", "Close during gameplay"),
    ("razer", "RGB/peripheral software — CPU polling", "Close during gameplay"),
    ("wallpaper", "Wallpaper engine — GPU usage", "Pause during gameplay"),
    ("msmpeng", "Windows Defender scan", "Schedule scans for idle time"),
    ("antimalware", "Antivirus scan", "Schedule scans for idle time"),
    ("nvidiacontainer", "NVIDIA telemetry — CPU overhead", "Can be disabled if not using GeForce Experience"),
    ("lghub", "Logitech Hub — peripheral software", "Close during gameplay if not needed"),
    ("epicgameslauncher", "Epic Games — background updates", "Pause downloads"),
    ("battlenet", "Battle.net — background updates", "Pause downloads"),
];

pub fn collect_hardware_info() -> HardwareInfo {
    let mut sys = System::new_all();
    sys.refresh_all();

    let cpu_model = sys
        .cpus()
        .first()
        .map(|c| c.brand().to_string())
        .unwrap_or_else(|| "Unknown CPU".to_string());

    let cpu_cores = sys.physical_core_count().unwrap_or(0) as u32;
    let cpu_threads = sys.cpus().len() as u32;
    let cpu_usage = sys.global_cpu_info().cpu_usage();
    let cpu_freq = sys.cpus().first().map(|c| c.frequency()).unwrap_or(0);

    let ram_total_mb = sys.total_memory() / (1024 * 1024);
    let ram_used_mb = sys.used_memory() / (1024 * 1024);
    let ram_available_mb = sys.available_memory() / (1024 * 1024);

    let storage_types = detect_storage_types();
    let disks_info = Disks::new_with_refreshed_list();
    let disks: Vec<DiskInfo> = disks_info
        .iter()
        .map(|d| {
            let mount = d.mount_point().to_string_lossy().to_string();
            let st = storage_types
                .iter()
                .find(|(m, _)| mount.starts_with(m))
                .map(|(_, t)| t.clone())
                .unwrap_or_else(|| "Unknown".to_string());
            DiskInfo {
                name: d.name().to_string_lossy().to_string(),
                mount_point: mount,
                total_gb: d.total_space() as f64 / (1024.0 * 1024.0 * 1024.0),
                free_gb: d.available_space() as f64 / (1024.0 * 1024.0 * 1024.0),
                is_removable: d.is_removable(),
                storage_type: st,
            }
        })
        .collect();

    let (gpu_model, gpu_vram, gpu_driver) = detect_gpu_details();

    let display_refresh_hz = detect_display_refresh_rate();
    let windows_gaming = detect_windows_gaming_settings();

    HardwareInfo {
        cpu_model,
        cpu_cores,
        cpu_threads,
        cpu_usage_percent: cpu_usage,
        cpu_freq_mhz: cpu_freq,
        ram_total_mb,
        ram_used_mb,
        ram_available_mb,
        gpu_model,
        gpu_vram_mb: gpu_vram,
        gpu_driver_version: gpu_driver,
        disks,
        os_name: System::name().unwrap_or_else(|| "Unknown".to_string()),
        os_version: System::os_version().unwrap_or_else(|| "Unknown".to_string()),
        hostname: System::host_name().unwrap_or_else(|| "Unknown".to_string()),
        display_refresh_hz,
        windows_gaming,
    }
}

pub fn collect_process_info(ignore_patterns: &[String]) -> Vec<ProcessInfo> {
    let mut sys = System::new_all();
    sys.refresh_all();
    std::thread::sleep(std::time::Duration::from_millis(200));
    sys.refresh_all();

    let logical_cpus = sys.cpus().len().max(1) as f32;

    let mut processes: Vec<ProcessInfo> = sys
        .processes()
        .values()
        .map(|p| {
            let name = p.name().to_lowercase();
            let ram_mb = p.memory() as f64 / (1024.0 * 1024.0);
            // sysinfo reports per-core CPU (0..100*cores); normalize to 0..100% system CPU like Task Manager
            let cpu = (p.cpu_usage() / logical_cpus).clamp(0.0, 100.0);

            let (category, is_hog, rec) = categorize_process(&name, ram_mb, cpu);

            ProcessInfo {
                name: p.name().to_string(),
                pid: p.pid().as_u32(),
                cpu_percent: cpu,
                ram_mb,
                category,
                is_resource_hog: is_hog,
                recommendation: rec,
            }
        })
        .filter(|p| p.ram_mb > 50.0 || p.cpu_percent > 1.0)
        .collect();

    processes.retain(|p| {
        let lower = p.name.to_lowercase();
        !ignore_patterns
            .iter()
            .any(|pattern| lower.contains(&pattern.to_lowercase()))
    });

    processes.sort_by(|a, b| {
        b.ram_mb
            .partial_cmp(&a.ram_mb)
            .unwrap_or(std::cmp::Ordering::Equal)
    });
    processes.truncate(30);
    processes
}

pub fn collect_telemetry_sample() -> TelemetrySample {
    let mut sys = System::new_all();
    sys.refresh_all();
    std::thread::sleep(std::time::Duration::from_millis(100));
    sys.refresh_all();

    let logical_cpus = sys.cpus().len().max(1) as f32;

    let top_processes: Vec<ProcessSnapshot> = {
        let mut procs: Vec<_> = sys
            .processes()
            .values()
            .map(|p| ProcessSnapshot {
                name: p.name().to_string(),
                pid: p.pid().as_u32(),
                cpu_percent: (p.cpu_usage() / logical_cpus).clamp(0.0, 100.0),
                ram_mb: p.memory() as f64 / (1024.0 * 1024.0),
            })
            .filter(|p| p.ram_mb > 50.0 || p.cpu_percent > 1.0)
            .collect();
        procs.sort_by(|a, b| {
            b.cpu_percent
                .partial_cmp(&a.cpu_percent)
                .unwrap_or(std::cmp::Ordering::Equal)
        });
        procs.truncate(10);
        procs
    };

    TelemetrySample {
        timestamp: chrono::Utc::now().to_rfc3339(),
        cpu_percent: sys.global_cpu_info().cpu_usage().clamp(0.0, 100.0),
        ram_used_mb: sys.used_memory() / (1024 * 1024),
        ram_available_mb: sys.available_memory() / (1024 * 1024),
        top_processes,
    }
}

pub fn collect_self_metrics() -> SelfMetrics {
    let mut sys = System::new_all();
    sys.refresh_all();
    let logical_cpus = sys.cpus().len().max(1) as f32;
    let pid = sysinfo::get_current_pid().unwrap();

    match sys.process(pid) {
        Some(p) => SelfMetrics {
            cpu_percent: (p.cpu_usage() / logical_cpus).clamp(0.0, 100.0),
            ram_mb: p.memory() as f64 / (1024.0 * 1024.0),
        },
        None => SelfMetrics {
            cpu_percent: 0.0,
            ram_mb: 0.0,
        },
    }
}

pub fn is_process_running(process_name: &str) -> bool {
    let mut sys = System::new_all();
    sys.refresh_all();
    let lower = process_name.to_lowercase();
    sys.processes()
        .values()
        .any(|p| p.name().to_lowercase().contains(&lower))
}

fn categorize_process(name: &str, ram_mb: f64, cpu: f32) -> (String, bool, String) {
    for (pattern, category, recommendation) in RESOURCE_HOG_SIGNATURES {
        if name.contains(pattern) {
            let is_hog = ram_mb > 500.0 || cpu > 5.0;
            return (category.to_string(), is_hog, recommendation.to_string());
        }
    }

    if ram_mb > 1000.0 {
        return (
            "High memory usage".to_string(),
            true,
            "Consider closing if not needed during gameplay".to_string(),
        );
    }
    if cpu > 15.0 {
        return (
            "High CPU usage".to_string(),
            true,
            "May impact game performance".to_string(),
        );
    }

    ("System/Other".to_string(), false, String::new())
}

fn detect_display_refresh_rate() -> u32 {
    #[cfg(target_os = "windows")]
    {
        detect_display_refresh_rate_windows()
    }
    #[cfg(not(target_os = "windows"))]
    {
        0
    }
}

#[cfg(target_os = "windows")]
fn detect_display_refresh_rate_windows() -> u32 {
    use std::os::windows::process::CommandExt;
    let output = std::process::Command::new("powershell")
        .args([
            "-Command",
            "(Get-CimInstance Win32_VideoController | Select-Object -First 1).CurrentRefreshRate",
        ])
        .creation_flags(0x08000000)
        .output()
        .ok();
    output
        .and_then(|o| String::from_utf8_lossy(&o.stdout).trim().parse().ok())
        .unwrap_or(0)
}

fn detect_storage_types() -> Vec<(String, String)> {
    #[cfg(target_os = "windows")]
    {
        detect_storage_types_windows()
    }
    #[cfg(not(target_os = "windows"))]
    {
        Vec::new()
    }
}

#[cfg(target_os = "windows")]
fn detect_storage_types_windows() -> Vec<(String, String)> {
    use std::os::windows::process::CommandExt;
    let output = std::process::Command::new("powershell")
        .args([
            "-Command",
            "Get-PhysicalDisk | Select-Object DeviceId, MediaType | ConvertTo-Csv -NoTypeInformation",
        ])
        .creation_flags(0x08000000)
        .output()
        .ok();

    match output {
        Some(out) => {
            let text = String::from_utf8_lossy(&out.stdout);
            let mut results = Vec::new();
            for line in text.lines().skip(1) {
                let parts: Vec<&str> = line.split(',').collect();
                if parts.len() >= 2 {
                    let media_type = parts[1].trim().trim_matches('"');
                    let storage = match media_type {
                        "SSD" => "SSD",
                        "HDD" => "HDD",
                        _ => "Unknown",
                    };
                    results.push((String::new(), storage.to_string()));
                }
            }
            if results.len() == 1 {
                return vec![("".to_string(), results[0].1.clone())];
            }
            results
        }
        None => Vec::new(),
    }
}

fn detect_windows_gaming_settings() -> Option<WindowsGamingSettings> {
    #[cfg(target_os = "windows")]
    {
        Some(detect_windows_gaming_settings_impl())
    }
    #[cfg(not(target_os = "windows"))]
    {
        None
    }
}

#[cfg(target_os = "windows")]
fn detect_windows_gaming_settings_impl() -> WindowsGamingSettings {
    use std::os::windows::process::CommandExt;

    let game_mode_enabled = std::process::Command::new("reg")
        .args([
            "query",
            r"HKCU\Software\Microsoft\GameBar",
            "/v",
            "AutoGameModeEnabled",
        ])
        .creation_flags(0x08000000)
        .output()
        .ok()
        .and_then(|o| {
            let text = String::from_utf8_lossy(&o.stdout).to_string();
            if text.contains("0x1") {
                Some(true)
            } else if text.contains("0x0") {
                Some(false)
            } else {
                None
            }
        });

    let hardware_accelerated_gpu_scheduling = std::process::Command::new("reg")
        .args([
            "query",
            r"HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers",
            "/v",
            "HwSchMode",
        ])
        .creation_flags(0x08000000)
        .output()
        .ok()
        .and_then(|o| {
            let text = String::from_utf8_lossy(&o.stdout).to_string();
            if text.contains("0x2") {
                Some(true)
            } else if text.contains("0x1") || text.contains("0x0") {
                Some(false)
            } else {
                None
            }
        });

    let variable_refresh_rate = std::process::Command::new("reg")
        .args([
            "query",
            r"HKCU\Software\Microsoft\DirectX\UserGpuPreferences",
            "/v",
            "DirectXUserGlobalSettings",
        ])
        .creation_flags(0x08000000)
        .output()
        .ok()
        .and_then(|o| {
            let text = String::from_utf8_lossy(&o.stdout).to_string();
            if text.contains("VRROptimizeEnable=1") {
                Some(true)
            } else if text.contains("VRROptimizeEnable=0") {
                Some(false)
            } else {
                None
            }
        });

    WindowsGamingSettings {
        game_mode_enabled,
        hardware_accelerated_gpu_scheduling,
        variable_refresh_rate,
    }
}

fn detect_gpu_details() -> (String, u64, String) {
    #[cfg(target_os = "windows")]
    {
        detect_gpu_windows()
    }
    #[cfg(target_os = "macos")]
    {
        ("GPU detection available on Windows".to_string(), 0, String::new())
    }
    #[cfg(not(any(target_os = "macos", target_os = "windows")))]
    {
        ("Unknown GPU".to_string(), 0, String::new())
    }
}

#[cfg(target_os = "windows")]
fn detect_gpu_windows() -> (String, u64, String) {
    use std::os::windows::process::CommandExt;
    use std::process::Command;

    let output = Command::new("wmic")
        .args(["path", "win32_videocontroller", "get", "name,adapterram,driverversion", "/format:csv"])
        .creation_flags(0x08000000)
        .output()
        .ok();

    match output {
        Some(out) => {
            let text = String::from_utf8_lossy(&out.stdout).to_string();
            let data_line = text.lines()
                .filter(|l| !l.trim().is_empty())
                .find(|l| !l.starts_with("Node"));

            match data_line {
                Some(line) => {
                    let parts: Vec<&str> = line.split(',').collect();
                    let name = parts.get(3).unwrap_or(&"Unknown GPU").trim().to_string();
                    let vram = parts.get(1)
                        .and_then(|v| v.trim().parse::<u64>().ok())
                        .map(|b| b / (1024 * 1024))
                        .unwrap_or(0);
                    let driver = parts.get(2).unwrap_or(&"").trim().to_string();
                    (name, vram, driver)
                }
                None => ("Unknown GPU".to_string(), 0, String::new()),
            }
        }
        None => ("Unknown GPU".to_string(), 0, String::new()),
    }
}
