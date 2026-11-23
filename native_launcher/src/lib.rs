//! Native Windows x64 `version.dll` proxy for Kingdom Come: Deliverance II.
//!
//! Placed in `<game>\Bin\Win64MasterMasterSteamPGO\version.dll`, Windows loads it
//! automatically when Steam starts `KingdomCome.exe`. All 17 `version.dll` APIs are
//! forwarded via `version.def` to `C:\Windows\System32\version.dll`.
//! On attach, a background thread launches `journal_supervisor.py` hidden inside a
//! `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` Win32 Job Object so the helper starts with
//! the game and terminates automatically when the game exits.

use std::ffi::OsString;
use std::fs;
use std::os::windows::ffi::{OsStrExt, OsStringExt};
use std::path::{Path, PathBuf};
use std::ptr;
use std::sync::atomic::{AtomicBool, Ordering};

type Bool = i32;
type Dword = u32;
type Handle = *mut std::ffi::c_void;
type HModule = *mut std::ffi::c_void;
type Lpcwstr = *const u16;
type Lpwstr = *mut u16;

const DLL_PROCESS_ATTACH: Dword = 1;
const DLL_PROCESS_DETACH: Dword = 0;
const CREATE_NO_WINDOW: Dword = 0x0800_0000;
const JOB_OBJECT_EXTENDED_LIMIT_INFORMATION: i32 = 9;
const JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: Dword = 0x0000_2000;

#[repr(C)]
#[derive(Default)]
struct StartupInfoW {
    cb: Dword,
    lp_reserved: Lpwstr,
    lp_desktop: Lpwstr,
    lp_title: Lpwstr,
    dw_x: Dword,
    dw_y: Dword,
    dw_x_size: Dword,
    dw_y_size: Dword,
    dw_x_count_chars: Dword,
    dw_y_count_chars: Dword,
    dw_fill_attribute: Dword,
    dw_flags: Dword,
    w_show_window: u16,
    cb_reserved2: u16,
    lp_reserved2: *mut u8,
    h_std_input: Handle,
    h_std_output: Handle,
    h_std_error: Handle,
}

#[repr(C)]
#[derive(Default)]
struct ProcessInformation {
    h_process: Handle,
    h_thread: Handle,
    dw_process_id: Dword,
    dw_thread_id: Dword,
}

#[repr(C)]
#[derive(Default)]
struct JobObjectBasicLimitInformation {
    per_process_user_time_limit: i64,
    per_job_user_time_limit: i64,
    limit_flags: Dword,
    minimum_working_set_size: usize,
    maximum_working_set_size: usize,
    active_process_limit: Dword,
    affinity: usize,
    priority_class: Dword,
    scheduling_class: Dword,
}

#[repr(C)]
#[derive(Default)]
struct IoCounters {
    read_operation_count: u64,
    write_operation_count: u64,
    other_operation_count: u64,
    read_transfer_count: u64,
    write_transfer_count: u64,
    other_transfer_count: u64,
}

#[repr(C)]
#[derive(Default)]
struct JobObjectExtendedLimitInformation {
    basic_limit_information: JobObjectBasicLimitInformation,
    io_info: IoCounters,
    process_memory_limit: usize,
    job_memory_limit: usize,
    peak_process_memory_used: usize,
    peak_job_memory_used: usize,
}

#[link(name = "kernel32")]
unsafe extern "system" {
    fn DisableThreadLibraryCalls(h_lib_module: HModule) -> Bool;
    fn CreateThread(
        lp_thread_attributes: *mut std::ffi::c_void,
        dw_stack_size: usize,
        lp_start_address: unsafe extern "system" fn(*mut std::ffi::c_void) -> Dword,
        lp_parameter: *mut std::ffi::c_void,
        dw_creation_flags: Dword,
        lp_thread_id: *mut Dword,
    ) -> Handle;
    fn GetModuleFileNameW(h_module: HModule, lp_filename: Lpwstr, n_size: Dword) -> Dword;
    fn CreateProcessW(
        lp_application_name: Lpcwstr,
        lp_command_line: Lpwstr,
        lp_process_attributes: *mut std::ffi::c_void,
        lp_thread_attributes: *mut std::ffi::c_void,
        b_inherit_handles: Bool,
        dw_creation_flags: Dword,
        lp_environment: *mut std::ffi::c_void,
        lp_current_directory: Lpcwstr,
        lp_startup_info: *const StartupInfoW,
        lp_process_information: *mut ProcessInformation,
    ) -> Bool;
    fn CreateJobObjectW(lp_job_attributes: *mut std::ffi::c_void, lp_name: Lpcwstr) -> Handle;
    fn SetInformationJobObject(
        h_job: Handle,
        job_object_information_class: i32,
        lp_job_object_information: *const std::ffi::c_void,
        cb_job_object_information_length: Dword,
    ) -> Bool;
    fn AssignProcessToJobObject(h_job: Handle, h_process: Handle) -> Bool;
    fn CloseHandle(h_object: Handle) -> Bool;
    fn GetLastError() -> Dword;
    fn LoadLibraryW(lp_lib_file_name: Lpcwstr) -> HModule;
    fn GetProcAddress(h_module: HModule, lp_proc_name: *const u8) -> *const u8;
}

const EXPORT_NAMES: [&[u8]; 17] = [
    b"GetFileVersionInfoA\0",
    b"GetFileVersionInfoByHandle\0",
    b"GetFileVersionInfoExA\0",
    b"GetFileVersionInfoExW\0",
    b"GetFileVersionInfoSizeA\0",
    b"GetFileVersionInfoSizeExA\0",
    b"GetFileVersionInfoSizeExW\0",
    b"GetFileVersionInfoSizeW\0",
    b"GetFileVersionInfoW\0",
    b"VerFindFileA\0",
    b"VerFindFileW\0",
    b"VerInstallFileA\0",
    b"VerInstallFileW\0",
    b"VerLanguageNameA\0",
    b"VerLanguageNameW\0",
    b"VerQueryValueA\0",
    b"VerQueryValueW\0",
];

#[unsafe(no_mangle)]
static mut ORIG_PROCS: [*const u8; 17] = [ptr::null(); 17];

fn init_system_version_procs() {
    let sys_path = to_wide_str(r"C:\Windows\System32\version.dll");
    let hmod = unsafe { LoadLibraryW(sys_path.as_ptr()) };
    if hmod.is_null() {
        return;
    }
    for (i, name) in EXPORT_NAMES.iter().enumerate() {
        let p = unsafe { GetProcAddress(hmod, name.as_ptr()) };
        unsafe {
            ORIG_PROCS[i] = p;
        }
    }
}

macro_rules! fwd_export {
    ($name:ident, $idx:literal) => {
        #[unsafe(no_mangle)]
        #[unsafe(naked)]
        pub unsafe extern "system" fn $name() {
            std::arch::naked_asm!(
                concat!("jmp qword ptr [rip + ORIG_PROCS + ", stringify!($idx), " * 8]")
            );
        }
    };
}

fwd_export!(GetFileVersionInfoA, 0);
fwd_export!(GetFileVersionInfoByHandle, 1);
fwd_export!(GetFileVersionInfoExA, 2);
fwd_export!(GetFileVersionInfoExW, 3);
fwd_export!(GetFileVersionInfoSizeA, 4);
fwd_export!(GetFileVersionInfoSizeExA, 5);
fwd_export!(GetFileVersionInfoSizeExW, 6);
fwd_export!(GetFileVersionInfoSizeW, 7);
fwd_export!(GetFileVersionInfoW, 8);
fwd_export!(VerFindFileA, 9);
fwd_export!(VerFindFileW, 10);
fwd_export!(VerInstallFileA, 11);
fwd_export!(VerInstallFileW, 12);
fwd_export!(VerLanguageNameA, 13);
fwd_export!(VerLanguageNameW, 14);
fwd_export!(VerQueryValueA, 15);
fwd_export!(VerQueryValueW, 16);

static STARTED: AtomicBool = AtomicBool::new(false);
static mut JOB_HANDLE: Handle = ptr::null_mut();

fn to_wide_null(s: &Path) -> Vec<u16> {
    s.as_os_str().encode_wide().chain(std::iter::once(0)).collect()
}

fn to_wide_str(s: &str) -> Vec<u16> {
    OsString::from(s)
        .encode_wide()
        .chain(std::iter::once(0))
        .collect()
}

fn get_exe_dir() -> Option<PathBuf> {
    let mut buf = vec![0u16; 32768];
    let len = unsafe { GetModuleFileNameW(ptr::null_mut(), buf.as_mut_ptr(), buf.len() as Dword) };
    if len == 0 {
        return None;
    }
    let os = OsString::from_wide(&buf[..len as usize]);
    PathBuf::from(os).parent().map(Path::to_path_buf)
}

fn resolve_game_dir(exe_dir: &Path) -> PathBuf {
    // <game>\Bin\Win64MasterMasterSteamPGO -> <game>
    exe_dir
        .parent()
        .and_then(|p| p.parent())
        .map(Path::to_path_buf)
        .unwrap_or_else(|| exe_dir.to_path_buf())
}

fn resolve_project_root(game_dir: &Path) -> PathBuf {
    let cfg = game_dir.join("Mods").join("lj_uiprobe").join("lj_bridge_root.txt");
    if let Ok(raw) = fs::read_to_string(&cfg) {
        let trimmed = raw.trim();
        if !trimmed.is_empty() {
            let p = PathBuf::from(trimmed);
            if p.join("tools").join("journal_supervisor.py").is_file() {
                return p;
            }
        }
    }
    PathBuf::from(r"D:\Проект\NewProject\LocalProject\other_projects\games\KCD2 mod")
}

fn find_pythonw() -> PathBuf {
    let preferred = PathBuf::from(r"C:\Python314\pythonw.exe");
    if preferred.is_file() {
        return preferred;
    }
    PathBuf::from("pythonw.exe")
}

unsafe extern "system" fn launcher_thread(_param: *mut std::ffi::c_void) -> Dword {
    let Some(exe_dir) = get_exe_dir() else {
        return 1;
    };
    let game_dir = resolve_game_dir(&exe_dir);
    let mod_dir = game_dir.join("Mods").join("lj_uiprobe");
    let log_path = mod_dir.join("lj_native_loader.log");

    // Only auto-start when actually running inside KingdomCome.exe (or test host if configured)
    let project_root = resolve_project_root(&game_dir);
    let supervisor = project_root.join("tools").join("journal_supervisor.py");
    if !supervisor.is_file() {
        let _ = fs::write(
            &log_path,
            format!("supervisor_not_found={}\n", supervisor.display()),
        );
        return 1;
    }

    let pyw = find_pythonw();
    let cmd_str = format!("\"{}\" -X utf8 \"{}\"", pyw.display(), supervisor.display());
    let mut cmd_w = to_wide_str(&cmd_str);
    let cwd_w = to_wide_null(&project_root);

    let mut si = StartupInfoW::default();
    si.cb = std::mem::size_of::<StartupInfoW>() as Dword;
    let mut pi = ProcessInformation::default();

    let job = unsafe { CreateJobObjectW(ptr::null_mut(), ptr::null()) };
    if !job.is_null() {
        let mut limits = JobObjectExtendedLimitInformation::default();
        limits.basic_limit_information.limit_flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        unsafe {
            SetInformationJobObject(
                job,
                JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                (&raw const limits).cast(),
                std::mem::size_of::<JobObjectExtendedLimitInformation>() as Dword,
            );
            JOB_HANDLE = job;
        }
    }

    let ok = unsafe {
        CreateProcessW(
            ptr::null(),
            cmd_w.as_mut_ptr(),
            ptr::null_mut(),
            ptr::null_mut(),
            0,
            CREATE_NO_WINDOW,
            ptr::null_mut(),
            cwd_w.as_ptr(),
            &si,
            &mut pi,
        )
    };

    if ok != 0 {
        if !job.is_null() {
            unsafe {
                AssignProcessToJobObject(job, pi.h_process);
            }
        }
        let _ = fs::write(
            &log_path,
            format!(
                "launched pid={} pyw={} root={}\n",
                pi.dw_process_id,
                pyw.display(),
                project_root.display()
            ),
        );
        unsafe {
            CloseHandle(pi.h_thread);
            CloseHandle(pi.h_process);
        }
    } else {
        let err = unsafe { GetLastError() };
        let _ = fs::write(&log_path, format!("create_process_failed err={err}\n"));
    }
    0
}

#[unsafe(no_mangle)]
pub unsafe extern "system" fn DllMain(
    hinst_dll: HModule,
    fdw_reason: Dword,
    _lpv_reserved: *mut std::ffi::c_void,
) -> Bool {
    if fdw_reason == DLL_PROCESS_ATTACH {
        unsafe {
            DisableThreadLibraryCalls(hinst_dll);
        }
        init_system_version_procs();
        if !STARTED.swap(true, Ordering::SeqCst) {
            let mut tid: Dword = 0;
            let th = unsafe {
                CreateThread(
                    ptr::null_mut(),
                    0,
                    launcher_thread,
                    ptr::null_mut(),
                    0,
                    &mut tid,
                )
            };
            if !th.is_null() {
                unsafe {
                    CloseHandle(th);
                }
            }
        }
    } else if fdw_reason == DLL_PROCESS_DETACH {
        unsafe {
            if !JOB_HANDLE.is_null() {
                CloseHandle(JOB_HANDLE);
                JOB_HANDLE = ptr::null_mut();
            }
        }
    }
    1
}
