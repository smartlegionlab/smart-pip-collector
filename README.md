# Smart Pip Collector <sup>v0.1.0</sup>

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

**Smart Pip Collector** — A utility for collecting all dependencies from `requirements.txt` files in a specified directory and downloading their archives for local installation.

---

## ⚠️ Disclaimer

**By using this software, you agree to the full disclaimer terms.**

**Summary:** Software provided "AS IS" without warranty. You assume all risks.

**Full legal disclaimer:** See [DISCLAIMER.md](https://github.com/smartlegionlab/smart-pip-collector/blob/master/DISCLAIMER.md)

---

### Why Use It

- Create a local pip package repository
- Work in isolated environments without internet access
- Backup dependencies of all your projects
- Migrate projects between machines
- Protection against PyPI blocks

### Features

- **Recursive search** — finds all `requirements.txt` in nested folders
- **Version awareness** — downloads specific package versions, creating `package/version/` structure
- **No duplicates** — groups same packages with different versions
- **Multithreading** — uses all CPU cores for maximum speed
- **Detailed reports** — JSON reports for each download + global report
- **Graceful shutdown** — proper Ctrl+C handling (1 press — stop, 2 — force)
- **Project tracking** — stores information about which projects use which dependency
- **Resume mode** — retry failed packages

### Installation

```bash
git clone https://github.com/smartlegionlab/smart-pip-collector.git
cd smart-pip-collector
```

### Usage

```bash
# Basic run
python app.py.py /path/to/your/projects

# With custom output directory
python app.py.py /path/to/your/projects --output ~/my_pip_backup

# With custom thread count
python app.py.py /path/to/your/projects --workers 16

# Resume failed downloads
python app.py.py /path/to/your/projects --resume
```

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
├── global_download_report.json
└── all_requirements.txt
```

### Report Formats

**Local report** (in each package folder):
```json
{
  "package": "requests",
  "version": "2.28.1",
  "download_time": "2024-01-15T10:30:00",
  "source_projects": ["project_a", "project_b"],
  "status": "success",
  "files": ["requests-2.28.1-py3-none-any.whl"]
}
```

**Global report** (`global_download_report.json`):
- Overall statistics
- Detailed information for each package
- Rate limiting and cancellation markers

### Parameters

| Parameter | Short | Description |
|-----------|-------|-------------|
| `directory` | | Directory to search for `requirements.txt` |
| `--output` | `-o` | Output folder (default `~/pip_packages`) |
| `--workers` | `-w` | Number of threads (default CPU×2) |
| `--resume` | `-r` | Resume mode for failed packages |

### Known Limitations

- Packages requiring compilation (with C extensions) may fail without system dependencies
- Non-standard links (git+, http) are ignored
- PyPI rate limiting is possible with very large number of requests

---

### Author

**Alexander Suvorov** (@smartlegionlab)

- GitHub: [@smartlegionlab](https://github.com/smartlegionlab)
- Project: [Smart Pip Collector](https://github.com/smartlegionlab/smart-pip-collector)

### License

[BSD 3-Clause License](LICENSE)
