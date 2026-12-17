# Smart Pip Collector <sup>v0.2.0</sup>

---

[![GitHub release (latest by date)](https://img.shields.io/github/v/release/smartlegionlab/smart-pip-collector)](https://github.com/smartlegionlab/smart-pip-collector/releases)
![GitHub top language](https://img.shields.io/github/languages/top/smartlegionlab/smart-pip-collector)
[![GitHub](https://img.shields.io/github/license/smartlegionlab/smart-pip-collector)](https://github.com/smartlegionlab/smart-pip-collector/blob/master/LICENSE)
![Python Version](https://img.shields.io/badge/python-3.8%2B-blue)
![Platform](https://img.shields.io/badge/platform-windows%20%7C%20linux%20%7C%20macos-lightgrey)
![GitHub last commit](https://img.shields.io/github/last-commit/smartlegionlab/smart-pip-collector)
[![GitHub stars](https://img.shields.io/github/stars/smartlegionlab/smart-pip-collector?style=social)](https://github.com/smartlegionlab/smart-pip-collector/stargazers)
[![GitHub forks](https://img.shields.io/github/forks/smartlegionlab/smart-pip-collector?style=social)](https://github.com/smartlegionlab/smart-pip-collector/network/members)

---

**Smart Pip Collector** collects dependencies from every `requirements.txt` file in a directory tree and downloads the corresponding archives into a versioned local layout suitable for offline installation.

---

## Disclaimer

Use of this software is governed by the terms in [DISCLAIMER.md](https://github.com/smartlegionlab/smart-pip-collector/blob/master/DISCLAIMER.md): the software is provided "AS IS", without warranty of any kind, and the user assumes all risk.

---

## When It Is Useful

- Building a local wheelhouse for pip
- Installing dependencies on machines without access to a package index
- Backing up the exact dependency set of several projects
- Migrating projects between machines or isolated networks
- Keeping a working copy of dependencies when the primary index is blocked or degraded

### Features

- **Recursive discovery** - scans the given directory tree for `requirements.txt`
- **Multiple download sources** - an ordered chain of adapters (local wheel directory, package index, mirrors); the next source is used automatically when the current one fails
- **Explicit index override** - `--index-url` pins a single index and disables the built-in mirror list
- **Source circuit breaker** - a source that fails twice in a row with a network-level error is disabled for the rest of the run, so a dead index does not stall every package
- **Version-aware layout** - pinned versions are stored as `package/version/`, unpinned ones in `package/`
- **Deduplication** - identical packages and versions found in several projects are downloaded once
- **Project tracking** - every package records the projects that require it
- **Concurrency** - thread pool sized from the CPU count, or set explicitly
- **Graceful shutdown** - the first Ctrl+C or SIGTERM cancels pending tasks and terminates running pip processes, the second forces exit
- **Resume mode** - `--resume` skips packages already downloaded successfully and retries the rest
- **Per-run artifacts** - every run creates a dated directory with a console log, a plain list of packages downloaded without errors, and a list of problems

## Requirements

- Python 3.8 or newer
- `pip` available as `python -m pip` for the interpreter that runs the script
- No third-party Python packages; `requirements.txt` in this repository is intentionally empty

## Installation

```bash
git clone https://github.com/smartlegionlab/smart-pip-collector.git
cd smart-pip-collector
```

The script is executed directly; installation into an environment is not required.

## Usage

```bash
# Default index and built-in fallback mirrors
python app.py /path/to/your/projects

# Explicit output directory
python app.py /path/to/your/projects --output ~/my_pip_backup

# Explicit thread count
python app.py /path/to/your/projects --workers 16

# Single pinned index, built-in mirrors disabled
python app.py /home/user/smart_repository_manager/user/repositories/ \
    --index-url https://mirrors.aliyun.com/pypi/simple/

# Mirror added after the primary index
python app.py /srv/projects --mirror https://pypi.tuna.tsinghua.edu.cn/simple/

# Fully offline: only the local wheel directory, no network sources
python app.py /srv/projects --find-links /srv/wheelhouse --offline

# Continue an interrupted or partially failed run
python app.py /path/to/your/projects --resume
```

### Download Sources

Download sources are tried in a fixed order until one of them succeeds:

1. `--find-links DIR` when given: local directory searched with `--no-index`, no network access
2. The primary index: `--index-url URL` when given, otherwise `https://pypi.org/simple/`
3. The built-in mirror list when `--index-url` is not given and `--no-fallback` is not set:
   `https://pypi.python.org/simple/`, `https://mirrors.aliyun.com/pypi/simple/`, `https://pypi.tuna.tsinghua.edu.cn/simple/`
4. `--mirror URL` entries, in the order given, repeatable

`--offline` reduces the chain to the single `--find-links` source. Any other combination is rejected.

Rules:

- Passing `--index-url` pins that index. The built-in mirror list is not used, only `--find-links` and explicit `--mirror` entries remain as additional sources.
- Without `--index-url` and without `--no-fallback`, the primary index is followed by the built-in mirrors.
- `--no-fallback` removes the built-in mirror list while keeping the primary index and any explicit sources.
- `--offline` disables every index source and requires `--find-links`.
- All sources implement one contract, `IndexAdapter.fetch(request) -> AdapterResult`. `PipIndexAdapter` resolves through a package index, `PipFindLinksAdapter` resolves through a local directory; the chain treats them interchangeably.
- Each package attempt is recorded per source in the package report and in the global report.

### Output Structure

```
~/pip_packages/
├── requests/
│   └── 2.28.1/
│       ├── requests-2.28.1-py3-none-any.whl
│       └── .download_report.json
├── django/
│   └── 4.2.1/
│       ├── Django-4.2.1-py3-none-any.whl
│       └── .download_report.json
├── six/
│   └── six-1.17.0-py2.py3-none-any.whl
├── all_requirements.txt
└── runs/
    └── 2026-03-08_14-22-01/
        ├── run.log
        ├── report.txt
        ├── downloaded.txt
        ├── problems.txt
        └── global_download_report.json
```

- Pinned versions go to `package/version/`; requirements without a version constraint go to `package/`.
- A failed attempt leaves `.error_report.json` next to the archives it managed to fetch.
- `all_requirements.txt` in the output root is rewritten on every run and contains the merged dependency set with the projects that require each entry.
- `runs/` contains one directory per run, named `YYYY-MM-DD_HH-MM-SS` (a numeric suffix is appended on collision). The directory is created before scanning starts, so an aborted or failed run still leaves a log and a report with everything processed up to that point.

### Run Artifacts

Every run writes its own directory under `runs/`:

| File                          | Content                                                                                                                                                                       |
|-------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `run.log`                     | Full console output of the run with ANSI color codes stripped, including warnings, per-package results and the final report                                                   |
| `report.txt`                  | Run metadata, the ordered list of download sources, then `DOWNLOADED WITHOUT ERRORS` and `PROBLEMS` sections                                                                  |
| `downloaded.txt`              | Only the successful set: one requirement per line with extras preserved, deduplicated across projects; includes packages downloaded by earlier runs and skipped by `--resume` |
| `problems.txt`                | Failed, rate limited, cancelled and not attempted packages with the summarized error of the last attempted source                                                             |
| `global_download_report.json` | Machine-readable report: counters, sources, per-package metadata with every source attempt                                                                                    |

`report.txt` layout:

```
Smart Pip Collector run report
============================================================
Run directory: /home/user/pip_packages/runs/2026-03-08_14-22-01
Started: 2026-03-08T14:22:01
Finished: 2026-03-08T14:26:37
Elapsed time: 00:04:36
Search directory: /home/user/projects
requirements.txt files: 12
Unique packages: 84
Version variants: 91
Download tasks: 91
Already downloaded, skipped by resume: 0
Downloaded in this run: 88
Interrupted by user: no

Download sources:
  1. pypi.org (https://pypi.org/simple/)
  2. mirrors.aliyun.com (https://mirrors.aliyun.com/pypi/simple/)

DOWNLOADED WITHOUT ERRORS (88)
------------------------------------------------------------
Django==4.2.1
requests==2.28.1
six
...

PROBLEMS (3)
------------------------------------------------------------
failed: mysqlclient (2.2.0) - ERROR: Could not build wheels for mysqlclient
rate limited: boto3 (latest) - ERROR: 429 Too Many Requests
cancelled: pandas (2.1.4) - interrupted by user
not attempted: numpy (1.26.4) - run stopped before the task was processed
```

### Report Formats

Per-package report (`.download_report.json` inside `package/version/`):

```json
{
  "package": "requests",
  "version": "2.28.1",
  "download_time": "2026-03-08T14:22:14",
  "source": "pypi.org",
  "source_location": "https://pypi.org/simple/",
  "source_projects": ["project_a", "project_b"],
  "status": "success",
  "files": ["requests-2.28.1-py3-none-any.whl"],
  "attempts": [
    {
      "source": "pypi.org",
      "success": true,
      "duration": 1.284,
      "rate_limited": false,
      "error": ""
    }
  ]
}
```

Global report (`runs/<timestamp>/global_download_report.json`):

```json
{
  "timestamp": "2026-03-08T14:26:37",
  "run_directory": "/home/user/pip_packages/runs/2026-03-08_14-22-01",
  "sources": ["pypi.org (https://pypi.org/simple/)"],
  "total_packages": 91,
  "successful": 88,
  "failed": 3,
  "rate_limited": 0,
  "cancelled": 0,
  "packages": []
}
```

### Offline Installation

```bash
python -m pip install --no-index --find-links ~/pip_packages -r ~/pip_packages/all_requirements.txt
```

Entries without a version constraint resolve to the newest archive present in the output directory.

### Parameters

| Parameter | Short | Default | Description |
|-----------|-------|---------|-------------|
| `directory` | | required | Directory searched recursively for `requirements.txt` |
| `--output` | `-o` | `~/pip_packages` | Output directory for archives and run artifacts |
| `--workers` | `-w` | CPU count x2 | Number of download threads |
| `--resume` | `-r` | off | Skip packages already downloaded successfully, retry the rest |
| `--index-url` | `-i` | `https://pypi.org/simple/` | Primary index; when set explicitly, the built-in mirror list is disabled |
| `--mirror` | `-m` | none | Additional index tried after the primary one, repeatable |
| `--find-links` | `-f` | none | Local directory with archives, tried before any index |
| `--no-fallback` | | off | Disable the built-in mirror list |
| `--offline` | | off | Use only `--find-links`, no index sources |
| `--timeout` | | `300` | Per-package download timeout in seconds |
| `--version` | | | Print the version and exit |

### Dependencies Parsing

- Pinned requirements (`==`) are downloaded as `package==version`
- Range specifiers (`>=`, `<=`, `~=`, `!=`, `>`, `<`) use the first specified version as the download target
- Extras (`package[extra]`) are preserved in the recorded requirement and split off the directory name
- Inline comments after `#` are stripped
- Environment markers after `;` are reported and ignored; the package is downloaded unconditionally
- VCS links (`git+`, `-e git+`), direct URLs (`https://`, `http://`) and pip options (`-r`, `--extra-index-url`) are skipped with a warning
- `requirements.txt` files inside `.git`, `.venv`, `venv`, `node_modules` and `__pycache__` are not scanned

### Known Limitations

- Packages that require compilation fail without the corresponding system toolchain and headers
- VCS links and direct URL requirements are not collected
- Environment markers are not evaluated; a package guarded by a platform-specific marker is downloaded for the current platform regardless of the marker
- An index that responds with errors other than network failures is not disabled; every package pays the retry cost against it
- Concurrent runs writing into the same output directory are not coordinated; resume state is derived from per-package reports on disk
- PyPI rate limiting is possible with a large number of requests; retry later with `--resume`

---

### Author

**Alexander Suvorov** (@smartlegionlab)

- GitHub: [@smartlegionlab](https://github.com/smartlegionlab)
- Project: [Smart Pip Collector](https://github.com/smartlegionlab/smart-pip-collector)

### License

[BSD 3-Clause License](LICENSE)
