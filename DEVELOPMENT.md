# Development

Technical notes for contributors and maintainers.

## Project layout

- `main.py` — book reader entry point.
- `main_02.py` — floating translator entry point.
- `reader/`, `popup/`, `translators/`, `ocr_providers/`, and `ui/` — application components.
- `setup/` — bootstrap script and runtime dependency lists.
- `tools/` - test runner, icon generator, and the PyInstaller specs/build script.
- `tests/` — automated test suite.
- `config/` — application logging configuration.

## Environment and tests

Capio supports Python 3.10 or newer. On Windows, `run.bat` and `run_float.bat`
create and maintain the application virtual environment. For a development
environment, install the runtime requirements from `setup/requirements.txt`
and run the isolated test suite with:

```powershell
.\.venv\Scripts\python.exe tools\runtests.py
```

Run one test class by passing its name, for example `TestFloat`, or a test
module such as `tests.test_chat`. The runner isolates test classes in separate
processes to avoid Qt GUI state leaking between tests.

## PDF opening and rendering performance

Some scanned or image-heavy books used to take a long time before their page
thumbnails finished rendering. The main PDF document itself was not necessarily
slow to open: measurements on a 382-page, 19.9 MB scanned book showed document
setup in about 122 ms and the first visible page rendered in about 297 ms, while
all thumbnails took about 37.9 seconds. In an earlier benchmark of that book,
thumbnail rendering took about 37.4 seconds.

The main bottleneck was eager rendering of every thumbnail at three times its
display width, at the same time as the reader was rendering visible pages.
Moving PyMuPDF work to a `QThread` did not isolate it from the GUI process, and
PyMuPDF explicitly warns against using it from multiple threads in one process.

The current implementation addresses this by:

- Rendering the first visible PDF pages before starting the thumbnail batch.
- Limiting thumbnail work to four spawned processes (or fewer on machines with
  fewer CPU cores). Each process opens its own `pymupdf.Document`; do not pass
  a document or page object between processes.
- Rendering thumbnails at the current displayed icon width, with RGB output
  and no alpha channel, rather than rendering oversized images for later
  downscaling.
- Rendering only the visible thumbnail rows plus one prefetch row on either
  side. Rows are rendered as the user scrolls; thumbnails outside that small
  working set are released and regenerated if revisited. Hiding the Pages pane
  releases its thumbnail image cache.
- Using a bounded multiprocessing queue and stopping/joining workers when a
  book is closed. `main.py` calls `multiprocessing.freeze_support()` for
  Windows/frozen application startup.
- Keeping the first-page render pump independent of zoom changes: a no-op
  initial fit must still schedule visible-page rendering.

Before visible-row rendering was added, the updated thumbnail worker rendered
all pages of the same 382-page book in about 11.1 seconds in a measured run,
down from about 37.4 seconds. The Pages pane now renders nearby thumbnails
on demand instead of delaying use while the whole book is processed. The
complete-book time still depends on the PDF: very large embedded scans or
complex vector pages can take longer.

When changing PDF performance code, preserve these constraints and benchmark
the stages separately: document open, page geometry/setup, first visible-page
render, and thumbnail completion. PyMuPDF's supported parallelism approach is
processes, not threads; each process must open the document independently.
`Pixmap.samples_mv` avoids an extra Python bytes copy, but a `QImage` wrapping
that memory must be copied before the pixmap goes out of scope.

References: [PyMuPDF multiprocessing recipe](https://pymupdf.readthedocs.io/en/latest/recipes-multiprocessing.html),
[PyMuPDF threading FAQ](https://pymupdf.readthedocs.io/en/latest/faq/index.html#does-pymupdf-support-multi-threading),
[Pixmap.samples_mv](https://pymupdf.readthedocs.io/en/latest/pixmap.html#Pixmap.samples_mv).

## Build the two .exe files

Both entry points are packaged as standalone one-file executables:

```bat
powershell -ExecutionPolicy Bypass -File tools\build_exes.ps1
```

That script regenerates the icons (`tools\make_icons.py` -> `assets\*.ico`) and
then runs one PyInstaller pass per spec:

| entry point  | spec                        | output                 | icon                  |
| ------------ | --------------------------- | ---------------------- | --------------------- |
| `main.py`    | `tools\capio_reader.spec`   | `dist\CapioReader.exe` | `capio-reader.ico`    |
| `main_02.py` | `tools\capio_float.spec`    | `dist\CapioFloat.exe`  | `capio-float.ico`     |

Keep both `.exe` files in the same folder: the floating translator looks for
`CapioReader.exe` beside itself when a document is dropped on it. Use the
checked-in specs rather than a bare `--onefile` line — `tools\capio_build.py`
is the only place that declares the `mss`/`pymupdf` shared libraries
PyInstaller otherwise drops, and it excludes the packages that make a one-file
build slow. The old `tools\capio.spec` still works and now produces the same
`CapioFloat.exe` as `tools\capio_float.spec`.

The icons are blue (reader) and orange (floating translator) so the two
taskbar buttons stay distinguishable at 16 px. `config\app_icon.py` applies the
`.ico` to the Qt application; do **not** call
`SetCurrentProcessExplicitAppUserModelID()` there — on Windows 11 an
AppUserModelID without a registered shortcut makes the taskbar button vanish
altogether (verified with a minimal Qt window).

## Notes

- Background page rendering and prefetch extraction now use `reader/pdf_process.py`.
  Each lazy spawned process owns its PDF; QThreads only handle IPC and QImage
  delivery. GUI-side editing stays on the GUI thread. Unsaved page deletions
  update the child with a document snapshot. Closing a book terminates its
  background process before deleting temporary source files.
- `config.settings.Settings` carries a private edit baseline. Preserve it with
  `copy_settings()` for editable copies. `save()` locks the shared store across
  processes and merges changes, including provider fields and dictionary entries.
  A plain dictionary remains an explicit full settings replacement.
- Workers use `translators/http_client.py` cancellation scopes to interrupt
  blocked HTTP sockets and CLI processes. Provider adapters must use that
  transport rather than importing requests directly.
- Text adapters use `request_user_prompt()` with `system_instructions()` to
  avoid duplicating the shared rules. `user_prompt()` remains available as a
  standalone prompt that includes its own rules.
- Tests block external network access, so an unmocked provider cannot consume
  API quota. Real local-TCP tests are skipped when loopback is unavailable.
  In restricted Windows environments only, set `CAPIO_TEST_POLL_LOOP=1` for
  mocked async I/O tests: a polling wakeup replaces asyncio's blocked socketpair.
  This mode does not validate actual networking or OS signal delivery; run those
  integration tests with the normal event-loop policy on a development machine.

- Chord symbols, figured-bass numbers and measure numbers are never translated.
