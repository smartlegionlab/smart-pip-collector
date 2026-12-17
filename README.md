# Smart Pip Collector <sup>v0.3.0</sup>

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
- **Resume mode** 
- **pip configuration respected** - without `--index-url` the index from `PIP_INDEX_URL` or `pip config` is used before the built-in defaults
- **Per-run artifacts** - every run creates `packages/<date>_<time>_<label>/` with the archives, a console log, a plain list of packages downloaded without errors and a list of problems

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
# Index from pip config or PIP_INDEX_URL, then pypi.org and the built-in mirrors
python app.py /path/to/your/projects

# Custom storage root
python app.py /path/to/your/projects --output ~/my_pip_storage

# Explicit thread count
python app.py /path/to/your/projects --workers 16

# Single pinned index, built-in mirrors disabled
python app.py /home/user/smart_repository_manager/user/repositories/ \
    --index-url https://mirrors.aliyun.com/pypi/simple/

# Mirror added after the primary index
python app.py /srv/projects --mirror https://pypi.tuna.tsinghua.edu.cn/simple/

# Fully offline: only the local wheel directory, no network sources
python app.py /srv/projects --find-links /srv/wheelhouse --offline

# Ignore the cache and download everything again
python app.py /path/to/your/projects --refresh
```

### Download Sources

Download sources are tried in a fixed order until one of them succeeds:

1. `--find-links DIR` when given, repeatable: local directory searched with `--no-index`, no network access
2. The index configured in pip when `--index-url` is not given: `PIP_INDEX_URL` or the `index-url` value from `pip config`
3. The primary index: `--index-url URL` when given, otherwise `https://pypi.org/simple/`
4. The built-in mirror list when `--index-url` is not given and `--no-fallback` is not set:
   `https://pypi.python.org/simple/`, `https://mirrors.aliyun.com/pypi/simple/`, `https://pypi.tuna.tsinghua.edu.cn/simple/`
5. `--mirror URL` entries, in the order given, repeatable

`--offline` reduces the chain to the single `--find-links` source. Any other combination is rejected.

Rules:

- Passing `--index-url` pins that index. The built-in mirror list is not used, only `--find-links` and explicit `--mirror` entries remain as additional sources.
- Without `--index-url` and without `--no-fallback`, the primary index is followed by the built-in mirrors.
- `--no-fallback` removes the built-in mirror list while keeping the primary index and any explicit sources.
- `--offline` disables every index source and requires `--find-links`.
- All sources implement one contract, `IndexAdapter.fetch(request) -> AdapterResult`. `PipIndexAdapter` resolves through a package index, `PipFindLinksAdapter` resolves through a local directory; the chain treats them interchangeably.
- Each package attempt is recorded per source in the package report and in the global report; `report.txt` summarises successful downloads per source.
- The source that succeeded last is moved to the front of the chain for the remaining packages, so a slow or dead index is not retried for every package.
- pip runs with `--timeout 15 --retries 1` and `--disable-pip-version-check` per attempt; the chain provides the retry across sources.

### Output Structure

The storage root is `~/smart-pip-collector` unless `--output` is given. It holds one archive cache shared by all runs and a separate directory per run.

```
~/smart-pip-collector/
├── packages/
│   ├── cache_index.json
│   ├── requests-2.28.1-py3-none-any.whl
│   ├── Django-4.2.1-py3-none-any.whl
│   └── six-1.17.0-py2.py3-none-any.whl
├── history.jsonl
└── runs/
    ├── 2026-03-08_14-22-01_repositories/
    │   ├── run.log
    │   ├── report.txt
    │   ├── downloaded.txt
    │   ├── problems.txt
    │   ├── all_requirements.txt
    │   └── global_download_report.json
    └── 2026-03-08_16-05-44_services/
        └── ...
```

- `packages/` is a flat directory: pip resolves archives from it with a single `--find-links`, and duplicate versions of the same package coexist because the file name is unique. Different versions of one package are never downloaded twice.
- The cache is shared: a second run of the same tree, or a run of another tree that needs the same package, reuses the archive.
- `runs/<date>_<time>_<label>/` holds the reports and the log of one run; the label is the name of the scanned directory, so runs of different source trees stay distinguishable. A numeric suffix is appended on collision.
- The run directory is created before scanning starts, so an aborted or failed run still leaves a log and a report with everything processed up to that point.
- `history.jsonl` in the storage root gets one JSON line per run: timestamps, label, search directory, run directory, counters, resolved unpinned versions and the interruption flag. It is append-only and never rewritten.

### Run Artifacts

Every run directory holds its own artifacts:

| File | Content |
|------|---------|
| `run.log` | Full console output of the run with ANSI color codes stripped, including warnings, per-package results and the final report |
| `report.txt` | Run metadata (storage root, run directory, label, search directory, sources, per-source counts), then `DOWNLOADED WITHOUT ERRORS` and `PROBLEMS` sections |
| `downloaded.txt` | Only the successful set: one requirement per line with extras preserved, deduplicated across projects; includes packages taken from the cache |
| `all_requirements.txt` | Merged set with resolved versions, pin notes and the projects that require each entry |
| `problems.txt` | Failed, rate limited, cancelled and not attempted packages with the summarized error of the last attempted source |
| `global_download_report.json` | Machine-readable report: counters, sources, per-package metadata with the cache flag and every source attempt |

`report.txt` layout:

```
Smart Pip Collector run report
============================================================
Storage root: /home/user/smart-pip-collector
Run directory: /home/user/smart-pip-collector/runs/2026-03-08_14-22-01_repositories
Run label: repositories
Started: 2026-03-08T14:22:01
Finished: 2026-03-08T14:26:37
Elapsed time: 00:04:36
Search directory: /home/user/projects
requirements.txt files: 12
Unique packages: 84
Version variants: 91
Download tasks: 91
Reused from cache: 74
Downloaded in this run: 14
Interrupted by user: no

Download sources:
  1. pip-config:mirror.local (https://mirror.local/simple/)
  2. pypi.org (https://pypi.org/simple/)

Successful downloads per source:
  mirror.local: 86
  pypi.org: 2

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

Cache index (`packages/cache_index.json`) records what the cache holds and what to validate against:

```json
{
  "version": 1,
  "files": {
    "requests-2.28.1-py3-none-any.whl": {
      "package": "requests",
      "version": "2.28.1",
      "size": 62574,
      "sha256": "942c5a758f98d790eaed1a29cb6eefc7ffb0d1cf364e0f5a0b2f6f8f3c0f2b8b",
      "source": "pypi.org",
      "added": "2026-03-08T14:22:14"
    }
  }
}
```

Global report (`global_download_report.json` in the run directory):

```json
{
  "timestamp": "2026-03-08T14:26:37",
  "run_directory": "/home/user/smart-pip-collector/runs/2026-03-08_14-22-01_repositories",
  "sources": ["pypi.org (https://pypi.org/simple/)"],
  "total_packages": 91,
  "successful": 88,
  "failed": 3,
  "rate_limited": 0,
  "cancelled": 0,
  "not_attempted": 0,
  "packages": []
}
```

Each entry in `packages` carries `package`, `version`, `success`, `cached`, `source`, `files`, `attempts` (one record per source with `duration`, `rate_limited` and the summarized `error`) and the error text for failed packages.

### Archive Cache

The cache is the single place where archives live. Before a package is downloaded, the cache is asked for an archive of that package and version (any version when the requirement is unpinned). A cached archive is accepted when:

- the file exists and its size matches `cache_index.json`
- the archive structure is readable: zip for wheels, tar for sdists
- the sha256 matches `cache_index.json` when a hash is recorded

A file that fails any check is deleted, removed from the index and downloaded again. `--no-verify` keeps only the size and structure checks, which is faster on large caches. `--refresh` bypasses the cache entirely.

Downloads go into a staging directory inside the cache and are moved into place only after pip reports success, so an incomplete or failed download never poisons the cache and parallel threads never touch each other's files.

### Cache Maintenance

The cache has no automatic eviction: deleting a working archive silently would cost a network round trip that may not be available later. Growth is controlled explicitly.

```bash
# Validate every archive, drop damaged files and stale index entries, print totals
python app.py --verify-cache

# Same checks without hashing, only sizes and archive structure
python app.py --verify-cache --no-verify
```

`--verify-cache` runs on its own: the directory argument is not required, nothing is scanned or downloaded and no run directory is created. Every ordinary run prints cache content (archive count, package count, size) before downloading.

Removing archives that are no longer needed is left to the operator: the cache is a plain directory, and entries keep their distribution and version in the file name.

### Unpinned Requirements

A requirement without a version constraint cannot be resolved without asking an index, and asking an index defeats offline use. The rule is therefore:

- if the cache holds any version of that package, the newest cached version is used and reported as the resolved version
- if the cache holds nothing, the archive is downloaded once and the version reported by the index is recorded
- `all_requirements.txt` always records the resolved version, so the artifact of a run is reproducible even when the source requirement was unpinned
- `--refresh` fetches the current release of an unpinned requirement and adds it to the cache next to the previous versions

The run report lists every unpinned requirement and the version it resolved to.

### Offline Installation

```bash
python -m pip install --no-index --find-links ~/smart-pip-collector/packages \
    -r ~/smart-pip-collector/runs/2026-03-08_14-22-01_repositories/all_requirements.txt
```

The `--find-links` path is the shared cache and does not change between runs. Entries without a version constraint resolve to the newest archive present in the cache.

### Parameters

| Parameter | Short | Default | Description |
|-----------|-------|---------|-------------|
| `directory` | | required | Directory searched recursively for `requirements.txt` |
| `--output` | `-o` | `~/smart-pip-collector` | Storage root; runs are created under `<root>/packages/` |
| `--workers` | `-w` | CPU count x2 | Number of download threads |
| `--refresh` | | off | Ignore the cache and download every package again |
| `--verify-cache` | | off | Validate the cache, drop damaged archives and stale index entries, then exit |
| `--no-verify` | | off | Validate cached archives by size and structure only, skip sha256 |
| `--resume` | `-r` | off | Deprecated no-op, cached archives are reused automatically |
| `--index-url` | `-i` | pip config, then `https://pypi.org/simple/` | Primary index; when set explicitly, pip config and the built-in mirror list are ignored |
| `--mirror` | `-m` | none | Additional index tried after the primary one, repeatable |
| `--find-links` | `-f` | none | Local directory with archives, tried before any index, repeatable |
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
- Concurrent runs share one cache without locking; two runs that need the same missing package may download it twice, the staging move keeps one consistent copy
- The cache is not pruned automatically; use `--verify-cache` to drop damaged archives and remove obsolete ones by hand
- An unpinned requirement is satisfied by the newest cached version, so a newer release is only fetched with `--refresh`
- PyPI rate limiting is possible with a large number of requests; retry the same command later, cached packages are skipped

---

### Author

**Alexander Suvorov** (@smartlegionlab)

- GitHub: [@smartlegionlab](https://github.com/smartlegionlab)
- Project: [Smart Pip Collector](https://github.com/smartlegionlab/smart-pip-collector)

### License

[BSD 3-Clause License](LICENSE)
