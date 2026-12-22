# MiniSkydive engine patch

DSH Skydive needs a few changes to the MiniSkydive engine. They are kept here as a patch so that you can read them before applying.

| Change | Why |
| --- | --- |
| `actions/background_input.py` (new) and a hook in `actions/windows_executor.py` | Sends clicks and keys to the target window without moving your mouse or taking the keyboard |
| `agent/runtime.py` | Adds the `verified` mode, which skips a second check when the model already confirmed the result on a fresh screenshot |
| `api/local_guard.py` (new) and one line in `api/server.py` | Rejects requests to the engine's local HTTP server that come from other websites |

## Supported version

Only MiniSkydive commit [`d72e5f66`](https://github.com/MiG-NJU/MiniSkydive/tree/d72e5f66d0000db580ab7c07d94491f832c74a06) (2026-12-19). `apply.py` checks every file first and changes nothing if the version differs.

If your MiniSkydive is newer, get the source of that commit and use its `src` folder in place of yours. Keep a copy of your own `src` folder.

## Apply

Close MiniSkydive and the DSH Skydive bar, then run this in the root of the repository:

```powershell
$py = "$env:LOCALAPPDATA\Programs\MiniSkydive\.venv\Scripts\python.exe"
& $py engine-patch\apply.py --check
& $py engine-patch\apply.py
```

`--check` prints `original`, `patched` or `other`. The original files are kept next to the changed ones as `*.orig`.

If MiniSkydive is in a different folder, add `--root <folder>`. The plugin itself currently expects the default folder.

## Undo

```powershell
& $py engine-patch\apply.py --revert
```

## Effect on MiniSkydive itself

The standalone MiniSkydive app also uses background input after this patch. Set the environment variable `SKYDIVE_INPUT_MODE=foreground` to get its original behaviour back.

## License

MiniSkydive and these changes are licensed under Apache-2.0. See `LICENSE` and `NOTICE` in the root of the repository.
