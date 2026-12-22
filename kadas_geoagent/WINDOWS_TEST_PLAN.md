# Windows test plan: KADAS 3 crash on prompt / Test Provider

Hand-off for a Claude session on Windows. Written 2026-12-22 on Linux, where the
failing code path cannot run. Branch: `fix/kadas3-native-crash` on
`kadas-albireo/GeoAgent`.

## Rules for this session

- **Never type an API key.** Aloha enters real keys herself. A fake key
  (`sk-or-invalid-test`) is enough for everything up to Phase 3.4: it still
  goes through the TLS handshake and the full request path.
- **Rename, never delete.** Move user folders aside with a `.bak-<date>` suffix
  so every step can be undone.
- **Don't push, tag or release anything.** Report results back to Aloha.
- **Don't change code to make a test pass.** If the fix doesn't hold, collect
  the evidence listed in Phase 2 and stop.
- Record the exact output of every check in the report (template at the end).

## Background (what we know, what we don't)

The client (Thierry) runs KADAS 3.0 alpha2 and alpha3 on Windows with the
OpenRouter provider. Plugin 0.2.0 (geoagent 1.8.2, installed in
`~\.open_geoagent\venv_py3.12`) worked on alpha2 in October. Plugin 0.3.2
crashes KADAS on every prompt and on Settings > **Test Provider**.

- **Verified:** `ProviderTestWorker.run` catches every Python `Exception`.
  KADAS closing therefore means a **native** fault (an access violation in a DLL
  or `.pyd`), not a Python error.
- **Verified:** 0.3.2 installs with `pip install --prefix --upgrade` into
  `~\.open_geoagent\prefix-py3.12`, with unbounded pins. Today that resolves
  to openai 3.74.1, httpx2/httpcore2 2.18.1, cryptography 51.0.1, jiter 0.21.0,
  pydantic-core 2.50.5 and more. The October-era set has openai 2.54.0,
  httpcore2 2.15.1, cryptography 50.0.2, jiter 0.17.0, pydantic-core 2.50.1.
- **Verified:** 0.3.2 put the old venv **and** the prefix on `sys.path`, and
  ran the old venv's `.pth` files.
- **Verified on Linux only:** the pinned set installs, and the OpenRouter call
  runs to a normal 401 with no crash. On Windows/macOS, httpcore2 builds its TLS
  context with `truststore` (ctypes into `crypt32.dll`); on Linux it does not.
  So the Linux result says nothing about the Windows path.
- **Unknown:** which component faults. The candidates are a December native
  wheel, the old-venv/new-prefix mix, or the truststore/crypt32 path.

The fix on this branch:

- pins the KADAS install with `qgis_geoagent/open_geoagent/constraints.txt`;
- installs into `prefix-py3.12-<first 8 hex of sha256(constraints.txt)>`
  (`prefix-py3.12-1a462b26` for the committed file, built with LF line endings);
- stops loading the venv in KADAS;
- writes `%USERPROFILE%\.kadas\geoagent_crash.log` on a native crash;
- adds the October crash guards (`_kadas_guards.py`).

## Phase 0: Set up

1. **Get the branch.**
   ```powershell
   git clone git@github.com:kadas-albireo/GeoAgent.git; cd GeoAgent
   git checkout fix/kadas3-native-crash
   git log -3 --oneline
   ```
   The test zip is the tracked `kadas_geoagent.zip` at the repo root, built on
   Linux from this branch. Check that its `kadas_geoagent/BUILD_INFO.txt` names
   the parent of the commit that added the zip.
2. **Get the released 0.3.2 zip** for the baseline:
   ```powershell
   gh release download 0.3.2 -R kadas-albireo/GeoAgent -D $env:TEMP\ga032
   ```
3. **Get KADAS 3.**
   - Ask Aloha for the exact alpha3 build Thierry uses; that is the best target.
   - Otherwise, use the newest successful "Build - Windows" run on KADAS `main`.
     On 2026-12-22 that was run 46369948095 (2026-11-30), with a portable zip
     of about 1.8 GB:
     ```powershell
     gh run download 46369948095 -R kadas-albireo/kadas-albireo2 -n kadas-win64-2026-11-30_0657.zip -D C:\kadas-test
     ```
   - Record the version from Help > About.
4. **Find KADAS' embedded Python**, which Phases 2 and 3 need:
   ```powershell
   Get-ChildItem C:\kadas-test -Recurse -Filter python.exe | Select FullName
   & "<that python.exe>" -c "import sys, ssl; print(sys.version, ssl.OPENSSL_VERSION)"
   ```
5. **Start from a clean state.** Rename any existing `%USERPROFILE%\.open_geoagent`
   and the `kadas_geoagent` plugin folder under
   `%APPDATA%\Kadas\Kadas\profiles\default\python\plugins\` to `*.bak-<date>`.

## Phase 1: Reproduce with released 0.3.2

1. Install the 0.3.2 zip as in `kadas_geoagent/INSTALL.md`, Part 1, then
   restart KADAS.
2. Go to Settings > Dependencies > **Install Dependencies**, wait, then restart.
3. Settings > Model: set provider `openrouter`, model `deepseek/deepseek-chat`,
   and the OpenRouter key to `sk-or-invalid-test`. Click **Test Provider**.
   - Expected if reproduced: KADAS closes.
   - Not reproduced: a "Provider Test Failed ... 401" dialog. Then also try a
     chat prompt "hi". If neither crashes, ask Aloha whether to retry with the
     0.2.0 venv present (Thierry's real state), and record it as not reproduced.
4. If it crashed, collect:
   ```powershell
   Get-WinEvent -FilterHashtable @{LogName='Application'; Id=1000} -MaxEvents 3 |
     Format-List TimeCreated, Message
   & "<kadas python.exe>" -m pip list --path "$env:USERPROFILE\.open_geoagent\prefix-py3.12\Lib\site-packages" > $env:TEMP\ga032-pip-list.txt
   ```
   The key lines are **Faulting module name** and **Exception code**
   (`0xc0000005` = access violation, `0xc0000409` = fail-fast).

## Phase 2: Isolate the faulting component (only if Phase 1 crashed)

A crash reproduced outside the GUI is much faster to bisect, so try that first.
Save this as `C:\kadas-test\repro.py`, outside any package directory:

```python
import faulthandler, os, sys, threading
faulthandler.enable(all_threads=True)
sys.path.insert(0, sys.argv[1])  # a prefix's Lib\site-packages
os.environ["OPENROUTER_API_KEY"] = "sk-or-invalid-test"

def run():
    try:
        import openai
        from geoagent import GeoAgentConfig
        from geoagent.core.model import resolve_model
        from strands import Agent
        print("openai", openai.__version__, flush=True)
        model = resolve_model(GeoAgentConfig(provider="openrouter",
            model="deepseek/deepseek-chat", temperature=0, max_tokens=64))
        Agent(model=model, tools=[], callback_handler=None)("Reply with exactly: ok")
        print("RESULT: success")
    except Exception as exc:
        print("RESULT: python exception:", type(exc).__name__, str(exc)[:300])

t = threading.Thread(target=run); t.start(); t.join()
print("exited cleanly")
```

Run it as
`& "<kadas python.exe>" -I C:\kadas-test\repro.py "$env:USERPROFILE\.open_geoagent\prefix-py3.12\Lib\site-packages"`.
"exited cleanly" with a 401 means no crash. A faulthandler dump or a silent
exit with a non-zero `$LASTEXITCODE` means it crashed.

1. **Standalone repro** against the 0.3.2 prefix. Does it crash?
   - If it does **not**, the crash needs KADAS itself (Qt, the KADAS Python
     init, the eMudhra ssl patch). Do steps 2 and 3 in the GUI instead.
2. **truststore test.** Rerun with `$env:SSL_CERT_FILE` set to the
   `certifi\cacert.pem` inside that prefix. httpcore2 then skips truststore.
   If the crash disappears, truststore/crypt32 is implicated.
3. **Bisect by package** (standalone repro only).
   - Build a clean pinned prefix:
     ```powershell
     & "<kadas python.exe>" -m pip install --prefix C:\kadas-test\pinned --constraint <repo>\qgis_geoagent\open_geoagent\constraints.txt "<wheel>[providers]" "strands-agents>=1.37" "pydantic>=2.0" "openai>=2.0" "anthropic>=0.40" "google-genai>=1.0" "ollama>=0.3" "strands-agents[litellm]>=1.37"
     ```
     `<wheel>` is `kadas_geoagent\open_geoagent\bundled\geoagent-*.whl`,
     extracted from the branch's `kadas_geoagent.zip`.
   - Confirm the repro does **not** crash against `C:\kadas-test\pinned\Lib\site-packages`.
   - Copy `pinned` to `bisect-N` once per group below. In each copy,
     `pip install --prefix C:\kadas-test\bisect-N --no-deps --upgrade <group>`,
     then run the repro:
     1. `openai==3.74.1`
     2. `httpx2==2.18.1 httpcore2==2.18.1`
     3. `cryptography==51.0.1`
     4. `jiter==0.21.0`
     5. `pydantic==2.14.4 pydantic-core==2.50.5`
     6. everything else in `$env:TEMP\ga032-pip-list.txt` that differs from
        `constraints.txt`
   - Record which group flips the result to a crash.

## Phase 3: Verify the fix

Do this **on top of** the Phase 1 state, since that is the client's upgrade
path. Then repeat steps 1 to 4 on a clean profile (Phase 0 step 5).

1. Install the branch's `kadas_geoagent.zip` over 0.3.2 (Install from ZIP),
   then restart KADAS.
2. Settings > Dependencies should report missing dependencies (new prefix).
   Click **Install Dependencies**, then restart. Check:
   - `%USERPROFILE%\.open_geoagent\prefix-py3.12-1a462b26` exists. A different
     hash is fine only if `constraints.txt` was re-saved with CRLF; record it.
   - The old `prefix-py3.12` is untouched.
   - `pip list --path <new prefix>\Lib\site-packages` shows openai 2.54.0,
     strands-agents 1.61.1, httpcore2 2.15.1.
3. In the KADAS Python console:
   ```python
   import sys; [p for p in sys.path if "open_geoagent" in p]
   ```
   Expected: only the new prefix, no `venv_py3.12`.
4. **Test Provider** with the fake key. Expected: the 401 dialog, and KADAS
   stays open. Then Aloha enters her real OpenRouter key. Expected:
   - Test Provider shows "Provider test succeeded".
   - The chat prompt "Reply with exactly: ok" gets an answer.
   - The chat prompt "Zoom to Bern and put a marker on the Bundeshaus" works.
5. `%USERPROFILE%\.kadas\geoagent_crash.log` exists and has a
   `--- KADAS session` line for each start.
6. **Standalone repro** (Phase 2 script) against the new prefix: no crash.

## Phase 4: Regression smoke for the October guards

Real key, KADAS 3, swisstopo basemap loaded. Each of these crashed KADAS 3 in
October. Each must now either work or fail with a message, and KADAS must stay
open:

1. "Compute a viewshed from the Gurten near Bern, 2 m observer height, 5 km radius"
2. "Draw a GPX route from Bern to Thun on the map"
3. "Make the lakes in the swisstopo basemap bright blue"
4. "Move the basemap below all other layers"

If KADAS crashes, attach the `geoagent_crash.log` tail and the Event Viewer entry.

## Report back (paste to Aloha)

```
KADAS build / About:
Windows version:
Phase 1 (0.3.2): crashed? Test Provider / chat:
  Faulting module + exception code:
Phase 2: standalone crash? / SSL_CERT_FILE removes crash? / bisect culprit group:
Phase 3 upgrade path: prefix dir name, pip list highlights, sys.path check,
  Test Provider fake key, real key, chat prompts:
Phase 3 clean profile: same items:
Phase 4: each prompt -> ok / message / crash:
geoagent_crash.log tail (if any crash):
Anything that deviated from this plan:
```
