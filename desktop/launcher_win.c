/*
 * Minimal open-source Windows launcher for KCD2 Language Journal.
 * Replaces PyInstaller's bootloader to avoid heuristic false positives
 * and nested base_library.zip archives.
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <wchar.h>
#include <stdlib.h>

typedef int (*Py_Main_fn)(int argc, wchar_t **argv);

static void show_err(const wchar_t *msg) {
    MessageBoxW(NULL, msg, L"KCD2 Language Journal", MB_OK | MB_ICONERROR);
}

int WINAPI wWinMain(HINSTANCE hInstance, HINSTANCE hPrevInstance, PWSTR pCmdLine, int nCmdShow) {
    (void)hInstance;
    (void)hPrevInstance;
    (void)pCmdLine;
    (void)nCmdShow;

    wchar_t exe_path[MAX_PATH];
    DWORD len = GetModuleFileNameW(NULL, exe_path, MAX_PATH);
    if (len == 0 || len >= MAX_PATH) {
        show_err(L"Failed to resolve executable path.");
        return 1;
    }

    wchar_t base_dir[MAX_PATH];
    wcscpy_s(base_dir, MAX_PATH, exe_path);
    wchar_t *last_slash = wcsrchr(base_dir, L'\\');
    if (!last_slash) {
        show_err(L"Invalid executable directory.");
        return 1;
    }
    *last_slash = L'\0';

    wchar_t internal_dir[MAX_PATH];
    wchar_t python_dll[MAX_PATH];
    wchar_t app_py[MAX_PATH];
    _snwprintf_s(internal_dir, MAX_PATH, _TRUNCATE, L"%ls\\_internal", base_dir);
    _snwprintf_s(python_dll, MAX_PATH, _TRUNCATE, L"%ls\\python312.dll", internal_dir);
    _snwprintf_s(app_py, MAX_PATH, _TRUNCATE, L"%ls\\desktop\\app.py", internal_dir);

    SetEnvironmentVariableW(L"PYTHONHOME", internal_dir);
    SetEnvironmentVariableW(L"PYTHONUTF8", L"1");
    SetEnvironmentVariableW(L"PYTHONDONTWRITEBYTECODE", L"1");

    HMODULE py_mod = LoadLibraryExW(python_dll, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (!py_mod) {
        show_err(L"Failed to load _internal\\python312.dll.");
        return 1;
    }

    Py_Main_fn py_main = (Py_Main_fn)GetProcAddress(py_mod, "Py_Main");
    if (!py_main) {
        show_err(L"Failed to locate Py_Main in python312.dll.");
        return 1;
    }

    int orig_argc = 0;
    wchar_t **orig_argv = CommandLineToArgvW(GetCommandLineW(), &orig_argc);
    if (!orig_argv || orig_argc < 1) {
        show_err(L"Failed to parse command line.");
        return 1;
    }

    /* new_argv: [exe_path, "-B", "-X", "utf8", app_py, orig_argv[1]...] */
    int new_argc = orig_argc + 4;
    wchar_t **new_argv = (wchar_t **)calloc((size_t)new_argc + 1, sizeof(wchar_t *));
    if (!new_argv) {
        LocalFree(orig_argv);
        return 1;
    }

    new_argv[0] = exe_path;
    new_argv[1] = L"-B";
    new_argv[2] = L"-X";
    new_argv[3] = L"utf8";
    new_argv[4] = app_py;
    for (int i = 1; i < orig_argc; ++i) {
        new_argv[i + 4] = orig_argv[i];
    }

    int rc = py_main(new_argc, new_argv);

    free(new_argv);
    LocalFree(orig_argv);
    return rc;
}
