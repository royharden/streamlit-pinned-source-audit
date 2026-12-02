# Streamlit pinned-source syntax audit

This Python 3.11 study checks two files from a pinned Streamlit source checkout.
It reports the declared usage-statistics default and checks the source syntax
for how AppTest writes a temporary script. The audit emits a JSON summary and
a separate diagnostic containing source-relative filenames and line numbers.

## Run the synthetic tests

From the product repository root in PowerShell:

```powershell
Push-Location study/streamlit
python -B -m unittest -v test_source_audit
Pop-Location
```

## Audit the pinned source

Set up a separate reference checkout from the product repository root. The
setup fetches public source, and the audit itself uses Python's standard library.

```powershell
$pin = 'b4203e7950fcfbe321c9ccdcce519ab382ae56ce'
git clone --no-checkout --config core.autocrlf=false https://github.com/streamlit/streamlit.git upstream/streamlit
git -C upstream/streamlit checkout --detach $pin
git -C upstream/streamlit remote get-url origin
git -C upstream/streamlit rev-parse HEAD
git -C upstream/streamlit status --porcelain
```

Check that the origin is the Streamlit URL above, HEAD equals the full pin,
and the worktree is clean. Then run the audit:

```powershell
python -B study/streamlit/source_audit.py --verified-commit $pin
```

The commit argument records the operator's Git check. The reader independently
checks the binary hashes of both source files before parsing their syntax.
It returns exit code 2 when an input is missing, changed or fails an invariant.

## Scope and attribution

The audit checks source syntax. It does not import Streamlit, execute AppTest,
or establish effective configuration, telemetry behavior or filesystem confinement.
The original AppTest runtime integration remained blocked on its isolation checks.

The reference is [Streamlit at the exact commit](https://github.com/streamlit/streamlit/commit/b4203e7950fcfbe321c9ccdcce519ab382ae56ce).
Streamlit's [Apache-2.0 license](https://github.com/streamlit/streamlit/blob/b4203e7950fcfbe321c9ccdcce519ab382ae56ce/LICENSE)
applies to the upstream project. Obtain the reference separately.
