// KCD2_JournalBridge.cpp
// Native ASI plugin for Kingdom Come: Deliverance II (without -devmode).
// Hooks CryGFxFileOpener::OpenFile in WHGame.dll so Scaleform LoadVars/XML
// can read live sync files (lj_dl_status.txt, lj_live_events.xml) directly from disk.

#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#pragma comment(lib, "user32.lib")
#include <cstdint>
#include <cstring>
#include <cstdio>
#include <string>
#include <vector>
#include <algorithm>
#include <atomic>
#include <mutex>

namespace {

static std::wstring g_gameRootDir;
static HMODULE g_whGame = nullptr;
static std::mutex g_choiceMutex;
static std::vector<std::string> g_pendingChoices;
static int g_activeChoiceIdx = 0;
static ULONGLONG g_activeSeqTickMs = 0;
static int g_hotkeyChoiceIdx = -1;
static ULONGLONG g_hotkeyTickMs = 0;
static ULONGLONG g_confirmTickMs = 0;
static ULONGLONG g_cancelTickMs = 0;
static std::atomic<bool> g_hasPendingChoices{false};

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

static std::string EscapeJsonStr(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (unsigned char c : s) {
        if (c == '"') out += "\\\"";
        else if (c == '\\') out += "\\\\";
        else if (c == '\n') out += "\\n";
        else if (c == '\r') out += "\\r";
        else if (c == '\t') out += "\\t";
        else if (c < 0x20) {
            char buf[8];
            std::snprintf(buf, sizeof(buf), "\\u%04x", (unsigned)c);
            out += buf;
        } else {
            out.push_back((char)c);
        }
    }
    return out;
}

static void AppendChoiceJsonLine(
    int selectedIdx,
    const std::vector<std::string>& options,
    const char* status = "uncertain",
    bool confirmed = false) {
    if (g_gameRootDir.empty() || options.empty()) return;
    std::wstring path = g_gameRootDir + L"\\Mods\\lj_uiprobe\\lj_dialog_choices.jsonl";
    SYSTEMTIME st{};
    GetLocalTime(&st);
    char tsBuf[32];
    std::snprintf(tsBuf, sizeof(tsBuf), "%04u-%02u-%02u %02u:%02u:%02u.%03u",
                  st.wYear, st.wMonth, st.wDay, st.wHour, st.wMinute, st.wSecond, st.wMilliseconds);

    std::string line = "{\"ts\":\"";
    line += tsBuf;
    line += "\",\"selected_idx\":";
    line += std::to_string(selectedIdx);
    line += ",\"confirmed\":";
    line += (confirmed ? "true" : "false");
    line += ",\"status\":\"";
    line += (status ? status : "uncertain");
    line += "\",\"options\":[";
    for (size_t i = 0; i < options.size(); ++i) {
        if (i > 0) line += ",";
        line += "\"";
        line += EscapeJsonStr(options[i]);
        line += "\"";
    }
    line += "]}\n";

    HANDLE h = CreateFileW(path.c_str(), FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE,
                           nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h != INVALID_HANDLE_VALUE) {
        DWORD written = 0;
        WriteFile(h, line.data(), (DWORD)line.size(), &written, nullptr);
        FlushFileBuffers(h);
        CloseHandle(h);
    }
}

static void AppendSubtitleJsonLine(const char* speaker, const char* text, bool isPlayer) {
    if (g_gameRootDir.empty() || !text || !text[0] || !speaker || !speaker[0]) return;
    std::wstring path = g_gameRootDir + L"\\Mods\\lj_uiprobe\\lj_subtitles.jsonl";
    SYSTEMTIME st{};
    GetLocalTime(&st);
    char tsBuf[32];
    std::snprintf(tsBuf, sizeof(tsBuf), "%04u-%02u-%02u %02u:%02u:%02u.%03u",
                  st.wYear, st.wMonth, st.wDay, st.wHour, st.wMinute, st.wSecond, st.wMilliseconds);

    std::string line = "{\"ts\":\"";
    line += tsBuf;
    line += "\",\"speaker\":\"";
    line += EscapeJsonStr(speaker);
    line += "\",\"is_player\":";
    line += (isPlayer ? "true" : "false");
    line += ",\"text\":\"";
    line += EscapeJsonStr(text);
    line += "\"}\n";

    HANDLE h = CreateFileW(path.c_str(), FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE,
                           nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h != INVALID_HANDLE_VALUE) {
        DWORD written = 0;
        WriteFile(h, line.data(), (DWORD)line.size(), &written, nullptr);
        FlushFileBuffers(h);
        CloseHandle(h);
    }
}

static const char* SafeReadCryPtr(const void* cryStrPtr) {
    if (!cryStrPtr) return "";
    __try {
        const char* s = *reinterpret_cast<const char* const*>(cryStrPtr);
        if (!s) return "";
        for (size_t i = 0; i < 2048; ++i) {
            if (s[i] == '\0') return s;
        }
        return "";
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return "";
    }
}

static bool SafeReadBoolPtr(const uint8_t* pBool, bool& outVal) {
    if (!pBool) return false;
    __try {
        outVal = (*pBool != 0);
        return true;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return false;
    }
}

using FnSendSubtitle = void(__fastcall*)(void* self, void* pFuncName, void* pText, void* pSpeaker, uint8_t* pIsPlayer);
static FnSendSubtitle g_origSendSubtitle = nullptr;

using FnSendSubtitlePre = void(__fastcall*)(void* self, void* pText, void* pSpeaker, uint8_t isPlayer, uint8_t force, uint8_t param6);
static FnSendSubtitlePre g_origSendSubtitlePre = nullptr;

static void __fastcall HookSendSubtitlePre(void* self, void* pText, void* pSpeaker, uint8_t isPlayer, uint8_t force, uint8_t param6) {
    const char* txt = SafeReadCryPtr(pText);
    const char* spk = SafeReadCryPtr(pSpeaker);
    if (txt && txt[0] && spk && spk[0]) {
        AppendSubtitleJsonLine(spk, txt, isPlayer != 0);
    }
    if (g_origSendSubtitlePre) {
        g_origSendSubtitlePre(self, pText, pSpeaker, isPlayer, force, param6);
    }
}

static void __fastcall HookSendSubtitle(void* self, void* pFuncName, void* pText, void* pSpeaker, uint8_t* pIsPlayer) {
    const char* fn = SafeReadCryPtr(pFuncName);
    if (fn && std::strcmp(fn, "SetSubtitles") == 0) {
        const char* txt = SafeReadCryPtr(pText);
        const char* spk = SafeReadCryPtr(pSpeaker);
        bool isPl = false;
        SafeReadBoolPtr(pIsPlayer, isPl);
        if (txt && txt[0] && spk && spk[0]) {
            AppendSubtitleJsonLine(spk, txt, isPl);
        }
    }
    if (g_origSendSubtitle) {
        g_origSendSubtitle(self, pFuncName, pText, pSpeaker, pIsPlayer);
    }
}

static const char* SafeReadCryString(const uint8_t* elem) {
    __try {
        // SDialogOption (0x28 bytes): +0x00 = CryString text/key, +0x08 = bool, +0x10 = CryString secondary
        for (size_t off : { size_t(0x00), size_t(0x10) }) {
            const char* s = *reinterpret_cast<const char* const*>(elem + off);
            if (!s || !s[0]) continue;
            for (size_t i = 0; i < 1024; ++i) {
                if (s[i] == '\0') return s;
            }
        }
        return "";
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return "";
    }
}

using FnUpdateDialogSeq = void(__fastcall*)(void* self, uint8_t flag);
static FnUpdateDialogSeq g_origUpdateDialogSeq = nullptr;

static bool SafeReadDialogVector(void* self, const uint8_t** outBegin, size_t* outCount) {
    __try {
        const uint8_t* vec = reinterpret_cast<const uint8_t*>(self) + 0x10;
        const uint8_t* begin = *reinterpret_cast<const uint8_t* const*>(vec);
        const uint8_t* end = *reinterpret_cast<const uint8_t* const*>(vec + 8);
        if (!end || end < begin) return false;
        size_t bytes = static_cast<size_t>(end - begin);
        if ((bytes % 0x28) != 0) return false;
        size_t count = bytes / 0x28;
        if (count > 32) return false;
        *outBegin = begin;
        *outCount = count;
        return true;
    } __except (EXCEPTION_EXECUTE_HANDLER) {
        return false;
    }
}

static void __fastcall HookUpdateDialogSeq(void* self, uint8_t flag) {
    if (self) {
        const uint8_t* begin = nullptr;
        size_t count = 0;
        if (SafeReadDialogVector(self, &begin, &count)) {
            if (count > 0 && begin) {
                std::vector<std::string> opts;
                opts.reserve(count);
                for (size_t i = 0; i < count; ++i) {
                    const char* txt = SafeReadCryString(begin + i * 0x28);
                    opts.emplace_back(txt ? txt : "");
                }
                std::lock_guard<std::mutex> lk(g_choiceMutex);
                if (opts != g_pendingChoices) {
                    g_pendingChoices = std::move(opts);
                    g_activeChoiceIdx = 0;
                    g_activeSeqTickMs = 0;
                    g_hotkeyChoiceIdx = -1;
                    g_hotkeyTickMs = 0;
                    g_confirmTickMs = 0;
                    g_cancelTickMs = 0;
                    g_hasPendingChoices.store(!g_pendingChoices.empty(), std::memory_order_release);
                }
            } else if (count == 0) {
                std::vector<std::string> toWrite;
                int selIdx = 0;
                const char* choiceStatus = "uncertain";
                bool choiceConfirmed = false;
                {
                    std::lock_guard<std::mutex> lk(g_choiceMutex);
                    g_hasPendingChoices.store(false, std::memory_order_release);
                    if (!g_pendingChoices.empty()) {
                        toWrite = std::move(g_pendingChoices);
                        g_pendingChoices.clear();
                        ULONGLONG nowMs = GetTickCount64();
                        bool escNow = (GetAsyncKeyState(VK_ESCAPE) & 0x8000) != 0;
                        bool ctrlNow = (GetAsyncKeyState(VK_CONTROL) & 0x8000) != 0;
                        bool confirmNow = ctrlNow ||
                                          (GetAsyncKeyState(0x45) & 0x8000) != 0 ||
                                          (GetAsyncKeyState(VK_SPACE) & 0x8000) != 0 ||
                                          (GetAsyncKeyState(VK_RETURN) & 0x8000) != 0 ||
                                          (GetAsyncKeyState(VK_LBUTTON) & 0x8000) != 0 ||
                                          (GetAsyncKeyState(0x31) & 0x8000) != 0 ||
                                          (GetAsyncKeyState(0x32) & 0x8000) != 0 ||
                                          (GetAsyncKeyState(0x33) & 0x8000) != 0 ||
                                          (GetAsyncKeyState(0x34) & 0x8000) != 0;
                        if (ctrlNow && toWrite.size() >= 2) {
                            selIdx = 1;
                        } else if (g_hotkeyChoiceIdx >= 0 &&
                                   g_hotkeyChoiceIdx < static_cast<int>(toWrite.size()) &&
                                   (nowMs - g_hotkeyTickMs) <= 2000 &&
                                   (g_activeChoiceIdx == 0 || g_hotkeyTickMs >= g_activeSeqTickMs)) {
                            selIdx = g_hotkeyChoiceIdx;
                        } else {
                            selIdx = g_activeChoiceIdx;
                        }

                        if (escNow || (g_cancelTickMs > g_confirmTickMs && (nowMs - g_cancelTickMs) <= 1500)) {
                            choiceStatus = "cancelled";
                            choiceConfirmed = false;
                        } else if (confirmNow || (g_confirmTickMs > 0 && (nowMs - g_confirmTickMs) <= 1500 && g_confirmTickMs >= g_cancelTickMs)) {
                            choiceStatus = "confirmed";
                            choiceConfirmed = true;
                        }

                        g_activeChoiceIdx = 0;
                        g_activeSeqTickMs = 0;
                        g_hotkeyChoiceIdx = -1;
                        g_hotkeyTickMs = 0;
                        g_confirmTickMs = 0;
                        g_cancelTickMs = 0;
                    }
                }
                if (!toWrite.empty()) {
                    AppendChoiceJsonLine(selIdx, toWrite, choiceStatus, choiceConfirmed);
                }
            }
        }
    }
    if (g_origUpdateDialogSeq) {
        g_origUpdateDialogSeq(self, flag);
    }
}

using FnSetActiveSeq = void(__fastcall*)(void* self, int index, uint8_t b1, uint8_t b2);
static FnSetActiveSeq g_origSetActiveSeq1 = nullptr;
static FnSetActiveSeq g_origSetActiveSeq2 = nullptr;
using FnSetActiveSeqHud = void(__fastcall*)(void* self, int index, int stopper);
static FnSetActiveSeqHud g_origSetActiveSeq3 = nullptr;

static void __fastcall HookSetActiveSeq1(void* self, int index, uint8_t b1, uint8_t b2) {
    {
        std::lock_guard<std::mutex> lk(g_choiceMutex);
        if (!g_pendingChoices.empty() && index >= 0 && index < (int)g_pendingChoices.size()) {
            if (index != g_activeChoiceIdx) {
                g_activeChoiceIdx = index;
                g_activeSeqTickMs = GetTickCount64();
            }
        }
    }
    if (g_origSetActiveSeq1) g_origSetActiveSeq1(self, index, b1, b2);
}

static void __fastcall HookSetActiveSeq2(void* self, int index, uint8_t b1, uint8_t b2) {
    {
        std::lock_guard<std::mutex> lk(g_choiceMutex);
        if (!g_pendingChoices.empty() && index >= 0 && index < (int)g_pendingChoices.size()) {
            if (index != g_activeChoiceIdx) {
                g_activeChoiceIdx = index;
                g_activeSeqTickMs = GetTickCount64();
            }
        }
    }
    if (g_origSetActiveSeq2) g_origSetActiveSeq2(self, index, b1, b2);
}

static void __fastcall HookSetActiveSeq3(void* self, int index, int stopper) {
    {
        std::lock_guard<std::mutex> lk(g_choiceMutex);
        if (!g_pendingChoices.empty() && index >= 0 && index < (int)g_pendingChoices.size()) {
            if (index != g_activeChoiceIdx) {
                g_activeChoiceIdx = index;
                g_activeSeqTickMs = GetTickCount64();
            }
        }
    }
    if (g_origSetActiveSeq3) g_origSetActiveSeq3(self, index, stopper);
}

static void* InstallTrampolineHook(uint8_t* target, void* hookFn, size_t copyLen) {
    if (!target || !hookFn || copyLen < 12) return nullptr;
    void* tramp = VirtualAlloc(nullptr, 64, MEM_COMMIT | MEM_RESERVE, PAGE_EXECUTE_READWRITE);
    if (!tramp) return nullptr;
    uint8_t* tp = reinterpret_cast<uint8_t*>(tramp);
    std::memcpy(tp, target, copyLen);
    tp[copyLen] = 0xFF; tp[copyLen + 1] = 0x25;
    std::memset(tp + copyLen + 2, 0, 4);
    uint64_t retAddr = reinterpret_cast<uint64_t>(target + copyLen);
    std::memcpy(tp + copyLen + 6, &retAddr, 8);

    DWORD oldProt = 0;
    if (!VirtualProtect(target, copyLen, PAGE_EXECUTE_READWRITE, &oldProt)) return nullptr;
    target[0] = 0x48; target[1] = 0xB8;
    uint64_t hookAddr = reinterpret_cast<uint64_t>(hookFn);
    std::memcpy(target + 2, &hookAddr, 8);
    target[10] = 0xFF; target[11] = 0xE0;
    for (size_t i = 12; i < copyLen; ++i) target[i] = 0x90;
    VirtualProtect(target, copyLen, oldProt, &oldProt);
    FlushInstructionCache(GetCurrentProcess(), target, copyLen);
    return tramp;
}

static void InstallDialogChoiceHooks() {
    if (!g_whGame) return;
    auto* dos = reinterpret_cast<IMAGE_DOS_HEADER*>(g_whGame);
    auto* nt = reinterpret_cast<IMAGE_NT_HEADERS64*>(reinterpret_cast<uint8_t*>(g_whGame) + dos->e_lfanew);
    uint8_t* base = reinterpret_cast<uint8_t*>(g_whGame);
    size_t imgSize = nt->OptionalHeader.SizeOfImage;

    // 1) UpdateDialogSequences (first 14 bytes have no RIP-relative addressing)
    const uint8_t patUpdate[] = {
        0x48, 0x8B, 0xC4, 0x48, 0x89, 0x58, 0x18, 0x48, 0x89, 0x70, 0x20,
        0x88, 0x50, 0x10, 0x55, 0x57, 0x41, 0x56, 0x48, 0x8D, 0x68, 0xA1,
        0x48, 0x81, 0xEC, 0x90, 0x00, 0x00, 0x00, 0x4C, 0x8D, 0x71
    };
    const char* maskUpdate = "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx";
    if (uint8_t* t = FindPattern(base, imgSize, patUpdate, maskUpdate)) {
        g_origUpdateDialogSeq = reinterpret_cast<FnUpdateDialogSeq>(
            InstallTrampolineHook(t, reinterpret_cast<void*>(&HookUpdateDialogSeq), 14));
        LogMsg(g_origUpdateDialogSeq ? "OK: Hooked UpdateDialogSequences" : "ERR: Failed trampoline UpdateDialogSequences");
    } else {
        LogMsg("WARN: UpdateDialogSequences pattern not found");
    }

    // 2) SetActiveSequenceChanged (both overloads share identical 30-byte prefix before RIP-relative LEA)
    const uint8_t patActive[] = {
        0x48, 0x89, 0x5C, 0x24, 0x18, 0x48, 0x89, 0x74, 0x24, 0x20,
        0x89, 0x54, 0x24, 0x10, 0x57, 0x48, 0x83, 0xEC, 0x30, 0x48,
        0x8B, 0xD9, 0xC7, 0x44, 0x24, 0x40, 0x00, 0x00, 0x00, 0x00, 0x48, 0x8D
    };
    const char* maskActive = "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx";
    if (uint8_t* t1 = FindPattern(base, imgSize, patActive, maskActive)) {
        g_origSetActiveSeq1 = reinterpret_cast<FnSetActiveSeq>(
            InstallTrampolineHook(t1, reinterpret_cast<void*>(&HookSetActiveSeq1), 15));
        LogMsg(g_origSetActiveSeq1 ? "OK: Hooked SetActiveSequenceChanged #1" : "ERR: Failed SetActiveSeq #1");
        size_t off1 = static_cast<size_t>(t1 - base) + 32;
        if (off1 < imgSize) {
            if (uint8_t* t2 = FindPattern(base + off1, imgSize - off1, patActive, maskActive)) {
                g_origSetActiveSeq2 = reinterpret_cast<FnSetActiveSeq>(
                    InstallTrampolineHook(t2, reinterpret_cast<void*>(&HookSetActiveSeq2), 15));
                LogMsg(g_origSetActiveSeq2 ? "OK: Hooked SetActiveSequenceChanged #2" : "ERR: Failed SetActiveSeq #2");
            }
        }
    } else {
        LogMsg("WARN: SetActiveSequenceChanged pattern not found");
    }

    // 2b) Primary HUD SetActiveSequenceChanged(this, int index, int stopper) at 0x1808BCE18
    const uint8_t patActiveHud[] = {
        0x44, 0x89, 0x44, 0x24, 0x18,
        0x89, 0x54, 0x24, 0x10,
        0x53, 0x48, 0x83, 0xEC, 0x20,
        0x48, 0x8B, 0xD9,
        0x48, 0x8D, 0x15, 0, 0, 0, 0,
        0x48, 0x8D, 0x4C, 0x24, 0x30
    };
    const char* maskActiveHud = "xxxxxxxxxxxxxxxxxxxx????xxxxx";
    if (uint8_t* t3 = FindPattern(base, imgSize, patActiveHud, maskActiveHud)) {
        g_origSetActiveSeq3 = reinterpret_cast<FnSetActiveSeqHud>(
            InstallTrampolineHook(t3, reinterpret_cast<void*>(&HookSetActiveSeq3), 14));
        LogMsg(g_origSetActiveSeq3 ? "OK: Hooked SetActiveSequenceChanged #3 (HUD)" : "ERR: Failed SetActiveSeq #3");
    } else {
        LogMsg("WARN: SetActiveSequenceChanged #3 pattern not found");
    }

    // 3) Pre-check SetSubtitles wrapper (FUN_181457948) so speaker names are captured even with subtitles disabled
    const uint8_t patSubPre[] = {
        0x48, 0x89, 0x5C, 0x24, 0x10,
        0x48, 0x89, 0x74, 0x24, 0x18,
        0x44, 0x88, 0x4C, 0x24, 0x20,
        0x55, 0x57, 0x41, 0x56,
        0x48, 0x8B, 0xEC,
        0x48, 0x83, 0xEC, 0x50,
        0xC7, 0x45, 0x20, 0x00, 0x00, 0x00
    };
    const char* maskSubPre = "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx";
    if (uint8_t* fnPre = FindPattern(base, imgSize, patSubPre, maskSubPre)) {
        g_origSendSubtitlePre = reinterpret_cast<FnSendSubtitlePre>(
            InstallTrampolineHook(fnPre, reinterpret_cast<void*>(&HookSendSubtitlePre), 15));
        LogMsg(g_origSendSubtitlePre ? "OK: Hooked SetSubtitlesPre" : "ERR: Failed SetSubtitlesPre trampoline");
    }

    // Fallback: SetSubtitles speaker/text hook via unique callsite around lea rdx, "SetSubtitles"
    if (!g_origSendSubtitlePre) {
        const uint8_t patSub[] = {
            0x48, 0x8D, 0x15, 0, 0, 0, 0,
            0x48, 0x8D, 0x4D, 0x20,
            0xE8, 0, 0, 0, 0,
            0x48, 0x8D, 0x45, 0x38,
            0x48, 0x8B, 0xCE,
            0x4C, 0x8D, 0x4D, 0xE0,
            0x48, 0x89, 0x44, 0x24, 0x20,
            0x4C, 0x8D, 0x45, 0xE8,
            0x48, 0x8D, 0x55, 0x20,
            0xE8
        };
        const char* maskSub = "xxx????xxxxx????xxxxxxxxxxxxxxxxxxxxxxxxx";
        if (uint8_t* cs = FindPattern(base, imgSize, patSub, maskSub)) {
            int32_t rel = *reinterpret_cast<const int32_t*>(cs + 41);
            uint8_t* fnSub = cs + 45 + rel;
            g_origSendSubtitle = reinterpret_cast<FnSendSubtitle>(
                InstallTrampolineHook(fnSub, reinterpret_cast<void*>(&HookSendSubtitle), 15));
            LogMsg(g_origSendSubtitle ? "OK: Hooked SetSubtitles" : "ERR: Failed SetSubtitles trampoline");
        } else {
            LogMsg("WARN: SetSubtitles pattern not found");
        }
    }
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
            InstallDialogChoiceHooks();
            for (;;) {
                if (g_hasPendingChoices.load(std::memory_order_acquire)) {
                    int detected = -1;
                    bool anyConfirm = false;
                    bool anyCancel = (GetAsyncKeyState(VK_ESCAPE) & 0x8000) != 0;
                    if (GetAsyncKeyState(VK_CONTROL) & 0x8000) {
                        detected = 1;
                        anyConfirm = true;
                    } else if (GetAsyncKeyState(0x45) & 0x8000) { // 'E'
                        detected = 0;
                        anyConfirm = true;
                    } else {
                        for (int k = 0; k < 4; ++k) {
                            if (GetAsyncKeyState(0x31 + k) & 0x8000) { // '1'..'4'
                                detected = k;
                                anyConfirm = true;
                                break;
                            }
                        }
                        if (!anyConfirm && (
                            (GetAsyncKeyState(VK_SPACE) & 0x8000) != 0 ||
                            (GetAsyncKeyState(VK_RETURN) & 0x8000) != 0 ||
                            (GetAsyncKeyState(VK_LBUTTON) & 0x8000) != 0)) {
                            anyConfirm = true;
                        }
                    }
                    if (detected >= 0 || anyConfirm || anyCancel) {
                        std::lock_guard<std::mutex> lk(g_choiceMutex);
                        if (!g_pendingChoices.empty()) {
                            ULONGLONG nowTick = GetTickCount64();
                            if (anyCancel) {
                                g_cancelTickMs = nowTick;
                            }
                            if (anyConfirm) {
                                g_confirmTickMs = nowTick;
                            }
                            if (detected >= 0 && detected < static_cast<int>(g_pendingChoices.size())) {
                                g_hotkeyChoiceIdx = detected;
                                g_hotkeyTickMs = nowTick;
                            }
                        }
                    }
                    Sleep(5);
                } else {
                    Sleep(25);
                }
            }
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
