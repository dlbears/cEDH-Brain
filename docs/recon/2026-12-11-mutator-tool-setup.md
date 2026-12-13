# Quality-gate tool setup (.tools/)

Updated 2026-12-13. The earlier version of this note pinned `tree-sitter-language-pack==0.5.0`. That was wrong:
0.5.0 has no `download` function, so the tools fail with it. The working pin is 1.5.0, as the plan 2 and plan 3
notes in `2026-12-09-source-recon.md` say. See "Why these pins" below for what was run.

## Install

```bash
uv run scripts/setup_tools.py            # clone, pin, install, and run each tool once
uv run scripts/setup_tools.py --check    # install nothing; only say whether each tool runs
```

`scripts/setup_tools.py` does all of this:

- Clones `crapper`, `dryer` and `mutator` (unclebob's repositories) into `.tools/crapper`, `.tools/dryer` and
  `.tools/mutator`, each at a fixed commit (the `TOOLS` table in the script).
- Gives each tool its own environment in `.tools/<tool>/.venv` (with `uv` when it is installed, otherwise with
  `python -m venv` and `pip`) and installs the tool with `tree-sitter==0.27.0` and `tree-sitter-language-pack==1.5.0`.
- Runs each tool once on `src/cedh_brain/cli.py` and prints `ok` or `FAILED` per tool. It exits 1 when a tool does not
  work.

It needs `git` and network access to github.com and pypi.org. On first use the tools also download the Python grammar
for tree-sitter (into `~/.cache/tree-sitter-language-pack`).

Facts that stay true:

- `.tools/` is git-ignored, so the clones are local-only and disposable. Running the script again repairs them.
- `crapper` must sit next to `mutator` (`../crapper`), because that is where the mutator gets namespace and function
  names. The script keeps that layout.
- A `git worktree` has no `.tools` of its own unless one is copied or installed into it. A copied `.tools` carries its
  own `.venv` environments, and a fix applied in one copy does not reach another.

## Run the gates

From the checkout root:

```bash
.tools/crapper/crapper --no-coverage --threshold 10 src/cedh_brain scripts
.tools/dryer/dryer --threshold 0.8 src/cedh_brain scripts
uv run scripts/mutate_progress.py --no-coverage --mutate-all src/cedh_brain/cli.py
```

- crapper prints every function with its complexity, worst first, and writes `.metrics/crap.edn`. With `--no-coverage`
  it scores complexity only, so no CRAP score is computed and `--threshold` cannot fail the run: read the top of the
  table. The gate the plans used is "no function at 10 or above".
- dryer prints candidate duplicates at or above the threshold and writes `.metrics/dry.edn`. It exits 0 after a report,
  so read the output.
- the mutator exits 0 when every mutant is killed and 3 when one survives.

## Why these pins

Checked on 2026-12-13 with the pinned tool commits, Python 3.12.3 and `tree-sitter` 0.27.0, by running crapper on
`src/cedh_brain/cli.py`:

| `tree-sitter-language-pack` | Result |
|---|---|
| 0.5.0 | fails: `ImportError: cannot import name 'download' from 'tree_sitter_language_pack'` |
| 1.5.0 | works (crapper, dryer and mutator) |
| 1.6.0 | works (crapper) |
| 1.8.0 | fails: `AttributeError: 'builtins.Parser' object has no attribute 'parse'` |
| 1.9.0 | fails: `TypeError: 'bytes' object is not an instance of 'str'` |
| 2.0.0, 2.2.0 | fails: the same `ImportError` as 0.5.0 |

The tools' own `pyproject.toml` files declare `tree-sitter-language-pack>=0.7`, which today resolves to a release that
fails. The pin is an override in each tool's environment, not an edit of the tool's checkout.

## Verify the mutator works

```bash
.tools/mutator/mutator --scan src/cedh_brain/cli.py
# expected first line:
Scan: 8 mutation sites in src/cedh_brain/cli.py
```

Any file with mutation sites works; `Scan: 0 mutation sites in …` for a site-free file (e.g.
`src/cedh_brain/commanders.py`) also proves the import chain is healthy.

## The wrapper's --mutator flag

`scripts/mutate_progress.py` walks up from the repository root — stopping after the first ancestor whose `.git` is a
directory, the main checkout, so a stray `.tools/mutator` higher up is never picked — to the nearest
`.tools/mutator/mutator` and picks the first candidate that passes a quick probe:
`<tool> --scan src/cedh_brain/commanders.py` must exit 0 and print a `Scan:` line (the probe is cheap — a scan runs no
tests — and is cached per path). Merely existing and being executable is not enough, because a copied `.tools` always
satisfies both while its venv may be broken; a broken copy is skipped and the walk falls through to the main
repository's copy. If no copy passes the probe, the wrapper prints a message naming this note and exits 2 before
running anything. `--mutator PATH` skips the search and uses the given path as it is:

```bash
python scripts/mutate_progress.py --mutator /path/to/main/.tools/mutator/mutator src/cedh_brain/cli.py
```
