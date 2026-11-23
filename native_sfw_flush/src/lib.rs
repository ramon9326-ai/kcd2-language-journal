//! Tiny IAT-hook ASI plugin for KCD2_SoundFramework.asi:
//! Immediately calls fflush(stream) whenever KCD2_SoundFramework writes a SpeakLog line.
//! Writes diagnostics to lj_sfw_flush.log beside this ASI. Disable via lj_sfw_flush.disabled.
#![allow(non_snake_case, non_camel_case_types)]

use core::ffi::c_void;
use core::sync::atomic::{AtomicBool, AtomicUsize, Ordering};

type HMODULE = *mut c_void;
type HANDLE = *mut c_void;
type BOOL = i32;
type DWORD = u32;
type FwriteFn = unsafe extern "C" fn(*const u8, usize, usize, *mut c_void) -> usize;
type FputcFn = unsafe extern "C" fn(i32, *mut c_void) -> i32;
type FflushFn = unsafe extern "C" fn(*mut c_void) -> i32;

const DLL_PROCESS_ATTACH: DWORD = 1;
const PAGE_READWRITE: DWORD = 0x04;
const GENERIC_WRITE: DWORD = 0x4000_0000;
const CREATE_ALWAYS: DWORD = 2;
const OPEN_ALWAYS: DWORD = 4;
const FILE_ATTRIBUTE_NORMAL: DWORD = 0x80;
const INVALID_HANDLE_VALUE: isize = -1;

static ORIG_FWRITE: AtomicUsize = AtomicUsize::new(0);
static ORIG_FPUTC: AtomicUsize = AtomicUsize::new(0);
static ORIG_FFLUSH: AtomicUsize = AtomicUsize::new(0);
static SPEAKLOG_STREAM: AtomicUsize = AtomicUsize::new(0);
static FIRST_FLUSH_LOGGED: AtomicBool = AtomicBool::new(false);
static H_SELF: AtomicUsize = AtomicUsize::new(0);

#[link(name = "kernel32")]
extern "system" {
    fn DisableThreadLibraryCalls(hLibModule: HMODULE) -> BOOL;
    fn CreateThread(
        lpThreadAttributes: *mut c_void,
        dwStackSize: usize,
        lpStartAddress: unsafe extern "system" fn(*mut c_void) -> DWORD,
        lpParameter: *mut c_void,
        dwCreationFlags: DWORD,
        lpThreadId: *mut DWORD,
    ) -> HANDLE;
    fn CloseHandle(hObject: HANDLE) -> BOOL;
    fn Sleep(dwMilliseconds: DWORD);
    fn GetModuleHandleA(lpModuleName: *const u8) -> HMODULE;
    fn GetModuleFileNameA(hModule: HMODULE, lpFilename: *mut u8, nSize: DWORD) -> DWORD;
    fn GetFileAttributesA(lpFileName: *const u8) -> DWORD;
    fn CreateFileA(
        lpFileName: *const u8,
        dwDesiredAccess: DWORD,
        dwShareMode: DWORD,
        lpSecurityAttributes: *mut c_void,
        dwCreationDisposition: DWORD,
        dwFlagsAndAttributes: DWORD,
        hTemplateFile: HANDLE,
    ) -> HANDLE;
    fn SetFilePointer(hFile: HANDLE, lDistanceToMove: i32, lpDistanceToMoveHigh: *mut i32, dwMoveMethod: DWORD) -> DWORD;
    fn WriteFile(
        hFile: HANDLE,
        lpBuffer: *const u8,
        nNumberOfBytesToWrite: DWORD,
        lpNumberOfBytesWritten: *mut DWORD,
        lpOverlapped: *mut c_void,
    ) -> BOOL;
    fn VirtualProtect(
        lpAddress: *mut c_void,
        dwSize: usize,
        flNewProtect: DWORD,
        lpflOldProtect: *mut DWORD,
    ) -> BOOL;
}

unsafe fn build_sibling_path(suffix: &[u8], out: &mut [u8; 512]) -> bool {
    let h = H_SELF.load(Ordering::Acquire) as HMODULE;
    let len = GetModuleFileNameA(h, out.as_mut_ptr(), 480) as usize;
    if len == 0 || len >= 480 {
        return false;
    }
    let mut slash = len;
    while slash > 0 {
        slash -= 1;
        if out[slash] == b'\\' || out[slash] == b'/' {
            slash += 1;
            break;
        }
    }
    if slash + suffix.len() >= out.len() {
        return false;
    }
    out[slash..slash + suffix.len()].copy_from_slice(suffix);
    true
}

unsafe fn write_diag(msg: &[u8], truncate: bool) {
    let mut path = [0u8; 512];
    if !build_sibling_path(b"lj_sfw_flush.log\0", &mut path) {
        return;
    }
    let disp = if truncate { CREATE_ALWAYS } else { OPEN_ALWAYS };
    let fh = CreateFileA(
        path.as_ptr(),
        GENERIC_WRITE,
        3,
        core::ptr::null_mut(),
        disp,
        FILE_ATTRIBUTE_NORMAL,
        core::ptr::null_mut(),
    );
    if fh as isize == INVALID_HANDLE_VALUE {
        return;
    }
    if !truncate {
        SetFilePointer(fh, 0, core::ptr::null_mut(), 2);
    }
    let mut written: DWORD = 0;
    WriteFile(fh, msg.as_ptr(), msg.len() as DWORD, &mut written, core::ptr::null_mut());
    CloseHandle(fh);
}

unsafe fn is_disabled() -> bool {
    let mut path = [0u8; 512];
    if !build_sibling_path(b"lj_sfw_flush.disabled\0", &mut path) {
        return false;
    }
    GetFileAttributesA(path.as_ptr()) != 0xFFFF_FFFF
}

unsafe extern "C" fn hook_fwrite(
    buf: *const u8,
    size: usize,
    count: usize,
    stream: *mut c_void,
) -> usize {
    let orig: FwriteFn = core::mem::transmute(ORIG_FWRITE.load(Ordering::Acquire));
    let written = orig(buf, size, count, stream);
    let total = size.saturating_mul(count);
    if !buf.is_null() && !stream.is_null() && total >= 1 && total <= 8192 {
        let slice = core::slice::from_raw_parts(buf, total);
        let is_speak = slice.windows(9).any(|w| w == b"SpeakLog:");
        if is_speak {
            SPEAKLOG_STREAM.store(stream as usize, Ordering::Release);
        }
        if is_speak || (SPEAKLOG_STREAM.load(Ordering::Acquire) == stream as usize && slice.contains(&b'\n')) {
            let flush_addr = ORIG_FFLUSH.load(Ordering::Acquire);
            if flush_addr != 0 {
                let fflush_fn: FflushFn = core::mem::transmute(flush_addr);
                let _ = fflush_fn(stream);
                if is_speak && !FIRST_FLUSH_LOGGED.swap(true, Ordering::AcqRel) {
                    write_diag(b"FIRST_SPEAKLOG_FLUSHED\r\n", false);
                }
            }
        }
    }
    written
}

unsafe extern "C" fn hook_fputc(ch: i32, stream: *mut c_void) -> i32 {
    let orig: FputcFn = core::mem::transmute(ORIG_FPUTC.load(Ordering::Acquire));
    let res = orig(ch, stream);
    if ch == b'\n' as i32 && !stream.is_null() && SPEAKLOG_STREAM.load(Ordering::Acquire) == stream as usize {
        let flush_addr = ORIG_FFLUSH.load(Ordering::Acquire);
        if flush_addr != 0 {
            let fflush_fn: FflushFn = core::mem::transmute(flush_addr);
            let _ = fflush_fn(stream);
        }
    }
    res
}

unsafe fn cstr_eq_ignore_ascii_case(ptr: *const u8, target: &[u8]) -> bool {
    if ptr.is_null() {
        return false;
    }
    for (i, &b) in target.iter().enumerate() {
        let c = *ptr.add(i);
        if c == 0 || !c.eq_ignore_ascii_case(&b) {
            return false;
        }
    }
    *ptr.add(target.len()) == 0
}

unsafe fn patch_sfx_iat(base: *const u8) -> &'static [u8] {
    if *(base as *const u16) != 0x5A4D {
        return b"HOOK_FAILED invalid_dos_header\r\n";
    }
    let e_lfanew = *(base.add(0x3C) as *const i32) as usize;
    let nt = base.add(e_lfanew);
    if *(nt as *const u32) != 0x0000_4550 {
        return b"HOOK_FAILED invalid_pe_header\r\n";
    }
    let imp_rva = *(nt.add(24 + 120) as *const u32) as usize;
    if imp_rva == 0 {
        return b"HOOK_FAILED no_import_dir\r\n";
    }
    #[repr(C)]
    struct ImageImportDescriptor {
        orig_first_thunk: u32,
        time_date_stamp: u32,
        forwarder_chain: u32,
        name_rva: u32,
        first_thunk: u32,
    }
    let mut desc = base.add(imp_rva) as *const ImageImportDescriptor;
    let mut fwrite_slot: *mut usize = core::ptr::null_mut();
    let mut fputc_slot: *mut usize = core::ptr::null_mut();
    let mut fflush_addr: usize = 0;

    while (*desc).name_rva != 0 {
        let dll_name = base.add((*desc).name_rva as usize);
        if cstr_eq_ignore_ascii_case(dll_name, b"api-ms-win-crt-stdio-l1-1-0.dll") {
            let ilt_rva = if (*desc).orig_first_thunk != 0 {
                (*desc).orig_first_thunk
            } else {
                (*desc).first_thunk
            } as usize;
            let mut ilt = base.add(ilt_rva) as *const u64;
            let mut iat = base.add((*desc).first_thunk as usize) as *mut usize;
            while *ilt != 0 {
                if (*ilt & (1u64 << 63)) == 0 {
                    let name_ptr = base.add((*ilt as usize) + 2);
                    if cstr_eq_ignore_ascii_case(name_ptr, b"fwrite") {
                        fwrite_slot = iat;
                    } else if cstr_eq_ignore_ascii_case(name_ptr, b"fputc") {
                        fputc_slot = iat;
                    } else if cstr_eq_ignore_ascii_case(name_ptr, b"fflush") {
                        fflush_addr = *iat;
                    }
                }
                ilt = ilt.add(1);
                iat = iat.add(1);
            }
        }
        desc = desc.add(1);
    }

    if fwrite_slot.is_null() || fflush_addr == 0 {
        return b"HOOK_UNSUPPORTED missing_fwrite_or_fflush\r\n";
    }
    ORIG_FFLUSH.store(fflush_addr, Ordering::Release);
    ORIG_FWRITE.store(*fwrite_slot, Ordering::Release);

    let mut old_prot: DWORD = 0;
    if VirtualProtect(
        fwrite_slot as *mut c_void,
        core::mem::size_of::<usize>(),
        PAGE_READWRITE,
        &mut old_prot,
    ) != 0
    {
        *fwrite_slot = hook_fwrite as *const () as usize;
        let mut tmp: DWORD = 0;
        VirtualProtect(
            fwrite_slot as *mut c_void,
            core::mem::size_of::<usize>(),
            old_prot,
            &mut tmp,
        );
    } else {
        return b"HOOK_FAILED virtual_protect_fwrite\r\n";
    }
    if !fputc_slot.is_null() {
        ORIG_FPUTC.store(*fputc_slot, Ordering::Release);
        let mut old_p2: DWORD = 0;
        if VirtualProtect(
            fputc_slot as *mut c_void,
            core::mem::size_of::<usize>(),
            PAGE_READWRITE,
            &mut old_p2,
        ) != 0
        {
            *fputc_slot = hook_fputc as *const () as usize;
            let mut tmp2: DWORD = 0;
            VirtualProtect(
                fputc_slot as *mut c_void,
                core::mem::size_of::<usize>(),
                old_p2,
                &mut tmp2,
            );
        }
        return b"HOOK_INSTALLED fwrite+fputc+fflush\r\n";
    }
    b"HOOK_INSTALLED fwrite+fflush\r\n"
}

unsafe extern "system" fn worker(_: *mut c_void) -> DWORD {
    if is_disabled() {
        write_diag(b"HOOK_DISABLED lj_sfw_flush.disabled_present\r\n", true);
        return 0;
    }
    for _ in 0..300 {
        let h = GetModuleHandleA(b"KCD2_SoundFramework.asi\0".as_ptr());
        if !h.is_null() {
            let status = patch_sfx_iat(h as *const u8);
            write_diag(status, true);
            return 0;
        }
        Sleep(100);
    }
    write_diag(b"HOOK_FAILED soundframework_not_loaded\r\n", true);
    0
}

#[no_mangle]
pub unsafe extern "system" fn DllMain(
    hinst: HMODULE,
    reason: DWORD,
    _reserved: *mut c_void,
) -> BOOL {
    if reason == DLL_PROCESS_ATTACH {
        H_SELF.store(hinst as usize, Ordering::Release);
        DisableThreadLibraryCalls(hinst);
        let th = CreateThread(core::ptr::null_mut(), 0, worker, core::ptr::null_mut(), 0, core::ptr::null_mut());
        if !th.is_null() {
            CloseHandle(th);
        }
    }
    1
}
