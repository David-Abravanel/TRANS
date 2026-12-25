#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>

/* Load the private interpreter in this console. No PATH lookup, shell
   parsing, child console or dependency on a machine Python installation. */
typedef int (__cdecl *PythonMain)(int, wchar_t **);

int wmain(int argc, wchar_t **argv) {
    wchar_t runtime[32768];
    DWORD len = GetModuleFileNameW(NULL, runtime, ARRAYSIZE(runtime));
    if (!len || len >= ARRAYSIZE(runtime)) return 1;
    wchar_t *slash = wcsrchr(runtime, L'\\');
    if (!slash) return 1;
    *slash = L'\0';
    if (wcscat_s(runtime, ARRAYSIZE(runtime), L"\\..\\runtime\\python313.dll")) return 1;
    HMODULE python = LoadLibraryExW(runtime, NULL,
        LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
    PythonMain run = python ? (PythonMain)GetProcAddress(python, "Py_Main") : NULL;
    if (!run) {
        fputws(L"TRANS: private runtime unavailable. Please reinstall TRANS.\n", stderr);
        return 1;
    }
    wchar_t **args = calloc((size_t)argc + 5, sizeof(*args));
    if (!args) return 1;
    args[0] = argv[0];
    args[1] = L"-I";
    args[2] = L"-B";
    args[3] = L"-m";
    args[4] = L"transcli";
    for (int i = 1; i < argc; i++) args[i + 4] = argv[i];
    return run(argc + 4, args);
}
