// KCD2_JournalBridge.cpp
// Native ASI plugin for Kingdom Come: Deliverance II (without -devmode).
// Hooks CryGFxFileOpener::OpenFile in WHGame.dll so Scaleform LoadVars/XML
// can read live sync files (lj_dl_status.txt, lj_live_events.xml) directly from disk.

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <cstdint>
#include <cstring>
#include <cstdio>
#include <string>
#include <vector>
#include <algorithm>

namespace {

static std::wstring g_gameRootDir;
static HMODULE g_whGame = nullptr;

// Original CryGFxFileOpener::OpenFile(this, const char* pUrl, int flags, int mode)
using FnOpenFile = void*(__fastcall*)(void* self, const char* pUrl, int flags, int mode);
static FnOpenFile g_origOpenFile = nullptr;
static uint8_t g_origBytes[16] = {};
static void* g_trampoline = nullptr;

static void LogMsg(const char* msg) {
    if (g_gameRootDir.empty()) return;
    std::wstring logPath = g_gameRootDir + L"\\Mods\\lj_uiprobe\\lj_asi_bridge.log";
    HANDLE h = CreateFileW(logPath.c_str(), FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE,
                           nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h != INVALID_HANDLE_VALUE) {
        DWORD written = 0;
        WriteFile(h, msg, (DWORD)std::strlen(msg), &written, nullptr);
        WriteFile(h, "\r\n", 2, &written, nullptr);
        CloseHandle(h);
    }
}

// Scaleform GFx 4.x GFile compatible memory-backed file (RefCount at +0x08).
struct MemoryGFile {
    // Must match GFile vtable layout (19 slots, destructor at slot 0).
    // Note: RefCount is at +0x08 (right after vptr) to match GRefCountBase.
    volatile long refCount;
    std::vector<uint8_t> data;
    size_t pos;
    std::string path;

    MemoryGFile(std::vector<uint8_t>&& buf, const char* pUrl)
        : refCount(1), data(std::move(buf)), pos(0), path(pUrl ? pUrl : "") {}

    virtual ~MemoryGFile() = default;
    virtual const char* GetFilePath() { return path.c_str(); }
    virtual bool IsValid() { return true; }
    virtual bool IsWritable() { return false; }
    virtual int32_t Tell() { return (int32_t)pos; }
    virtual int64_t LTell() { return (int64_t)pos; }
    virtual int32_t GetLength() { return (int32_t)data.size(); }
    virtual int64_t LGetLength() { return (int64_t)data.size(); }
    virtual int32_t GetErrorCode() { return 0; }
    virtual int32_t Write(const uint8_t*, int32_t) { return -1; }
    virtual int32_t Read(uint8_t* pbuf, int32_t numBytes) {
        if (!pbuf || numBytes <= 0 || pos >= data.size()) return 0;
        size_t avail = data.size() - pos;
        size_t toRead = (size_t)numBytes < avail ? (size_t)numBytes : avail;
        std::memcpy(pbuf, data.data() + pos, toRead);
        pos += toRead;
        return (int32_t)toRead;
    }
    virtual int32_t SkipBytes(int32_t numBytes) {
        if (numBytes <= 0) return 0;
        size_t avail = data.size() - pos;
        size_t skip = (size_t)numBytes < avail ? (size_t)numBytes : avail;
        pos += skip;
        return (int32_t)skip;
    }
    virtual int32_t BytesAvailable() {
        return pos < data.size() ? (int32_t)(data.size() - pos) : 0;
    }
    virtual bool Flush() { return true; }
    virtual int32_t Seek(int32_t offset, int32_t origin) {
        return (int32_t)LSeek((int64_t)offset, origin);
    }
    virtual int64_t LSeek(int64_t offset, int32_t origin) {
        int64_t base = 0;
        if (origin == 1) base = (int64_t)pos;          // Seek_Cur
        else if (origin == 2) base = (int64_t)data.size(); // Seek_End
        int64_t target = base + offset;
        if (target < 0) target = 0;
        if (target > (int64_t)data.size()) target = (int64_t)data.size();
        pos = (size_t)target;
        return (int64_t)pos;
    }
    virtual bool ChangeSize(int32_t) { return false; }
    virtual int32_t CopyFromStream(void*, int32_t) { return -1; }
    virtual bool Close() { return true; }
};

// Ensure refCount is right after vptr (+0x08) as required by Scaleform GRefCountBase.
static_assert(offsetof(MemoryGFile, refCount) == 8, "MemoryGFile::refCount must be at +0x08");

static bool ReadDiskFileBytes(const std::wstring& fullPath, std::vector<uint8_t>& out) {
    HANDLE h = CreateFileW(fullPath.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                           nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return false;
    LARGE_INTEGER sz = {};
    if (!GetFileSizeEx(h, &sz) || sz.QuadPart < 0 || sz.QuadPart > 32 * 1024 * 1024) {
        CloseHandle(h);
        return false;
    }
    out.resize((size_t)sz.QuadPart);
    DWORD total = 0;
    while (total < (DWORD)sz.QuadPart) {
        DWORD chunk = 0;
        if (!ReadFile(h, out.data() + total, (DWORD)sz.QuadPart - total, &chunk, nullptr) || chunk == 0) {
            break;
        }
        total += chunk;
    }
    CloseHandle(h);
    out.resize(total);
    return true;
}

static const char* MatchBridgeFile(const char* pUrl) {
    if (!pUrl) return nullptr;
    if (std::strstr(pUrl, "lj_dl_status.txt")) return "lj_dl_status.txt";
    if (std::strstr(pUrl, "lj_live_events.xml")) return "lj_live_events.xml";
    return nullptr;
}

static void* __fastcall HookOpenFile(void* self, const char* pUrl, int flags, int mode) {
    if (const char* fname = MatchBridgeFile(pUrl)) {
        if ((flags & ~0x21) == 0 && !g_gameRootDir.empty()) {
            std::wstring wname(fname, fname + std::strlen(fname));
            std::wstring candidates[4] = {
                g_gameRootDir + L"\\Mods\\lj_uiprobe\\Data\\Libs\\UI\\" + wname,
                g_gameRootDir + L"\\Data\\Libs\\UI\\" + wname,
                g_gameRootDir + L"\\Mods\\lj_uiprobe\\Data\\" + wname,
                g_gameRootDir + L"\\Data\\" + wname,
            };
            std::vector<uint8_t> buf;
            for (const auto& c : candidates) {
                if (ReadDiskFileBytes(c, buf)) {
                    return new MemoryGFile(std::move(buf), pUrl);
                }
            }
        }
    }
    return reinterpret_cast<FnOpenFile>(g_trampoline)(self, pUrl, flags, mode);
}

static uint8_t* FindPattern(uint8_t* base, size_t size, const uint8_t* pat, const char* mask) {
    size_t plen = std::strlen(mask);
    if (size < plen) return nullptr;
    for (size_t i = 0; i <= size - plen; ++i) {
        bool ok = true;
        for (size_t j = 0; j < plen; ++j) {
            if (mask[j] != '?' && base[i + j] != pat[j]) {
                ok = false;
                break;
            }
        }
        if (ok) return base + i;
    }
    return nullptr;
}

static bool InstallOpenFileHook() {
    g_whGame = GetModuleHandleW(L"WHGame.dll");
    if (!g_whGame) return false;

    auto* dos = reinterpret_cast<IMAGE_DOS_HEADER*>(g_whGame);
    auto* nt = reinterpret_cast<IMAGE_NT_HEADERS64*>(reinterpret_cast<uint8_t*>(g_whGame) + dos->e_lfanew);
    uint8_t* base = reinterpret_cast<uint8_t*>(g_whGame);
    size_t imgSize = nt->OptionalHeader.SizeOfImage;

    // CryGFxFileOpener::OpenFile prologue in WHGame.dll:
    // 48 89 5C 24 08 57 48 83 EC 30 41 8B D8 48 8D 0D ?? ?? ?? ?? 48 8B FA 89 5C 24 20 4C 8B CA 4C 8D 05 ?? ?? ?? ?? BA 48 00 00 00
    const uint8_t pat[] = {
        0x48, 0x89, 0x5C, 0x24, 0x08, 0x57, 0x48, 0x83, 0xEC, 0x30,
        0x41, 0x8B, 0xD8, 0x48, 0x8D, 0x0D, 0, 0, 0, 0,
        0x48, 0x8B, 0xFA, 0x89, 0x5C, 0x24, 0x20, 0x4C, 0x8B, 0xCA,
        0x4C, 0x8D, 0x05, 0, 0, 0, 0, 0xBA, 0x48, 0x00, 0x00, 0x00
    };
    const char* mask = "xxxxxxxxxxxxxxxx????xxxxxxxxxxxxx????xxxxx";

    uint8_t* target = FindPattern(base, imgSize, pat, mask);
    if (!target) {
        LogMsg("ERR: CryGFxFileOpener::OpenFile pattern not found");
        return false;
    }

    // Notice first 13 bytes are:
    // 48 89 5C 24 08 (5) + 57 (1) + 48 83 EC 30 (4) + 41 8B D8 (3) = 13 bytes? Wait:
    // +0x00: 48 89 5C 24 08 (5)
    // +0x05: 57 (1)
    // +0x06: 48 83 EC 30 (4)
    // +0x0A: 41 8B D8 (3)
    // +0x0D: 48 8D 0D disp32 (7) -> RIP-relative! So we must NOT copy +0x0D..+0x13 without fixing RIP,
    // OR we can use a 13-byte hook? A 64-bit abs jump needs 14 bytes (FF 25 00 00 00 00 <8B>) OR
    // 12 bytes: 48 B8 <8B> FF E0 (mov rax, addr; jmp rax) — RAX is volatile in x64 fastcall!
    // 12 bytes fits cleanly inside the first 13 bytes (before RIP-relative LEA at +0x0D)!

    void* tramp = VirtualAlloc(nullptr, 64, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE);
    if (!tramp) return false;
    uint8_t* tp = reinterpret_cast<uint8_t*>(tramp);
    std::memcpy(tp, target, 13);
    // Jump back to target + 13: FF 25 00 00 00 00 <8-byte addr>
    tp[13] = 0xFF; tp[14] = 0x25;
    std::memset(tp + 15, 0, 4);
    uint64_t retAddr = reinterpret_cast<uint64_t>(target + 13);
    std::memcpy(tp + 19, &retAddr, 8);
    g_trampoline = tramp;

    DWORD oldProt = 0;
    if (!VirtualProtect(target, 16, PAGE_EXECUTE_READWRITE, &oldProt)) return false;
    std::memcpy(g_origBytes, target, 13);
    // mov rax, HookOpenFile; jmp rax (12 bytes) + nop (1 byte)
    target[0] = 0x48; target[1] = 0xB8;
    uint64_t hookAddr = reinterpret_cast<uint64_t>(&HookOpenFile);
    std::memcpy(target + 2, &hookAddr, 8);
    target[10] = 0xFF; target[11] = 0xE0;
    target[12] = 0x90;
    VirtualProtect(target, 16, oldProt, &oldProt);
    FlushInstructionCache(GetCurrentProcess(), target, 16);

    char msg[128];
    std::snprintf(msg, sizeof(msg), "OK: Hooked CryGFxFileOpener::OpenFile at %p", (void*)target);
    LogMsg(msg);
    return true;
}

static DWORD WINAPI InitThread(LPVOID) {
    wchar_t exePath[MAX_PATH] = {};
    GetModuleFileNameW(nullptr, exePath, MAX_PATH);
    std::wstring dir(exePath);
    // Bin\Win64MasterMasterSteamPGO\KingdomCome.exe -> strip 3 path components
    for (int i = 0; i < 3; ++i) {
        size_t pos = dir.find_last_of(L"\\/");
        if (pos != std::wstring::npos) dir.resize(pos);
    }
    g_gameRootDir = dir;

    for (int i = 0; i < 120; ++i) {
        if (GetModuleHandleW(L"WHGame.dll")) {
            Sleep(500);
            InstallOpenFileHook();
            return 0;
        }
        Sleep(250);
    }
    LogMsg("ERR: WHGame.dll not loaded in time");
    return 0;
}

} // namespace

BOOL APIENTRY DllMain(HMODULE hModule, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(hModule);
        HANDLE hT = CreateThread(nullptr, 0, InitThread, nullptr, 0, nullptr);
        if (hT) CloseHandle(hT);
    }
    return TRUE;
}
