# Smart Pip Collector <sup>v0.1.0</sup>

---

[![GitHub release (latest by date)](https://img.shields.io/github/v/release/smartlegionlab/smart-pip-collector)](https://github.com/smartlegionlab/smart-pip-collector/releases)
![GitHub top language](https://img.shields.io/github/languages/top/smartlegionlab/smart-pip-collector)
[![GitHub](https://img.shields.io/github/license/smartlegionlab/smart-pip-collector)](https://github.com/smartlegionlab/smart-pip-collector/blob/master/LICENSE)
![Python Version](https://img.shields.io/badge/python-3.8%2B-blue)
![Platform](https://img.shields.io/badge/platform-windows%20%7C%20linux%20%7C%20macos-lightgrey)
![GitHub last commit](https://img.shields.io/github/last-commit/smartlegionlab/smart-pip-collector)

---

**Smart Pip Collector** — A utility for collecting all dependencies from `requirements.txt` files in a specified directory and downloading their archives for local installation.

### 🎯 Why Use It

- Create a local pip package repository
- Work in isolated environments without internet access
- Backup dependencies of all your projects
- Migrate projects between machines
- Protection against PyPI blocks

### ✨ Features

- 🔍 **Recursive search** — finds all `requirements.txt` in nested folders
- 📦 **Version awareness** — downloads specific package versions, creating `package/version/` structure
- 🧹 **No duplicates** — groups same packages with different versions
- ⚡ **Multithreading** — uses all CPU cores for maximum speed
- 📊 **Detailed reports** — JSON reports for each download + global report
- 🛡️ **Graceful shutdown** — proper Ctrl+C handling (1 press — stop, 2 — force)
- 📝 **Project tracking** — stores information about which projects use which dependency
- 🔄 **Resume mode** — retry failed packages

### 🚀 Installation

```bash
git clone https://github.com/smartlegionlab/smart-pip-collector.git
cd smart-pip-collector
```

### 📖 Usage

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

### 📁 Output Structure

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

### 📊 Report Formats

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

### 🔧 Parameters

| Parameter | Short | Description |
|-----------|-------|-------------|
| `directory` | | Directory to search for `requirements.txt` |
| `--output` | `-o` | Output folder (default `~/pip_packages`) |
| `--workers` | `-w` | Number of threads (default CPU×2) |
| `--resume` | `-r` | Resume mode for failed packages |

### ⚠️ Known Limitations

- Packages requiring compilation (with C extensions) may fail without system dependencies
- Non-standard links (git+, http) are ignored
- PyPI rate limiting is possible with very large number of requests

---

## ⚠️ DISCLAIMER

### COMPLETE AND UNCONDITIONAL WAIVER OF LIABILITY

**BY USING, DOWNLOADING, INSTALLING, COMPILING, OR OTHERWISE INTERACTING WITH THIS SOFTWARE (THE "SOFTWARE"), YOU (THE "USER") EXPRESSLY AND IRREVOCABLY AGREE TO THE FOLLOWING TERMS:**

#### 1. ABSOLUTE WAIVER OF LIABILITY

THE AUTHOR, COPYRIGHT HOLDER, AND CONTRIBUTORS (COLLECTIVELY, THE "AUTHOR") SHALL NOT BE HELD LIABLE UNDER ANY CIRCUMSTANCES, WHETHER IN CONTRACT, TORT (INCLUDING NEGLIGENCE), STRICT LIABILITY, OR ANY OTHER LEGAL OR EQUITABLE THEORY, FOR ANY:

- DIRECT, INDIRECT, INCIDENTAL, SPECIAL, CONSEQUENTIAL, OR EXEMPLARY DAMAGES
- LOSS OF PROFITS, REVENUE, OR DATA
- LOSS OF BUSINESS OPPORTUNITY OR GOODWILL
- SYSTEM FAILURE OR MALFUNCTION
- CORRUPTION OR LOSS OF FILES OR DATA
- UNAUTHORIZED ACCESS TO OR DELETION OF FILES
- HARDWARE DAMAGE OR FAILURE
- ANY OTHER DAMAGES OR LOSSES WHATSOEVER

**THIS WAIVER APPLIES EVEN IF THE AUTHOR HAS BEEN ADVISED OF THE POSSIBILITY OF SUCH DAMAGES.**

#### 2. UNCONDITIONAL ACCEPTANCE OF RISK

THE USER ACKNOWLEDGES AND ACCEPTS THAT:

- THE SOFTWARE IS PROVIDED "AS IS" AND "AS AVAILABLE" WITHOUT ANY WARRANTIES WHATSOEVER
- THE USER ASSUMES ALL RISKS ASSOCIATED WITH THE USE OF THIS SOFTWARE
- THE USER IS SOLELY RESPONSIBLE FOR BACKING UP ALL DATA BEFORE USING THE SOFTWARE
- THE USER IS SOLELY RESPONSIBLE FOR VERIFYING ALL ACTIONS PERFORMED BY THE SOFTWARE
- THE USER BEARS FULL RESPONSIBILITY FOR ANY CONSEQUENCES ARISING FROM THE USE OF THIS SOFTWARE

#### 3. NO WARRANTIES

TO THE MAXIMUM EXTENT PERMITTED BY APPLICABLE LAW, THE AUTHOR EXPRESSLY DISCLAIMS ALL WARRANTIES, WHETHER EXPRESS, IMPLIED, STATUTORY, OR OTHERWISE, INCLUDING BUT NOT LIMITED TO:

- WARRANTIES OF MERCHANTABILITY
- WARRANTIES OF FITNESS FOR A PARTICULAR PURPOSE
- WARRANTIES OF TITLE OR NON-INFRINGEMENT
- WARRANTIES OF ACCURACY, RELIABILITY, OR COMPLETENESS
- WARRANTIES OF UNINTERRUPTED OR ERROR-FREE OPERATION

---

## 🚧 DEVELOPMENT STATUS

### ALPHA SOFTWARE NOTICE

**THIS SOFTWARE IS IN ACTIVE DEVELOPMENT AND IS PROVIDED "AS IS" WITHOUT ANY WARRANTIES WHATSOEVER.**

#### 1. DEVELOPMENT STAGE

THE USER ACKNOWLEDGES AND ACCEPTS THAT:

- THIS SOFTWARE IS CURRENTLY IN **ALPHA DEVELOPMENT STAGE**
- THE SOFTWARE IS NOT YET FEATURE-COMPLETE OR STABLE
- THE SOFTWARE IS SUBJECT TO SIGNIFICANT CHANGES WITHOUT NOTICE
- THE SOFTWARE MAY CONTAIN BUGS, ERRORS, OR DEFICIENCIES
- THE SOFTWARE MAY NOT FUNCTION AS INTENDED OR DOCUMENTED
- THE SOFTWARE MAY NOT BE SUITABLE FOR PRODUCTION USE

#### 2. UNPREDICTABLE BEHAVIOR

THE USER UNDERSTANDS THAT THE SOFTWARE MAY EXHIBIT UNPREDICTABLE BEHAVIOR INCLUDING BUT NOT LIMITED TO:

- CRASHES OR FREEZES DURING OPERATION
- INCORRECT IDENTIFICATION OF DUPLICATE FILES
- FAILURE TO DETECT ACTUAL DUPLICATES
- ACCIDENTAL SELECTION OF INCORRECT FILES
- UNINTENDED MOVEMENT OR DELETION OF FILES
- DATA CORRUPTION OR LOSS
- PERFORMANCE DEGRADATION OR HANGS
- INCOMPATIBILITY WITH CERTAIN SYSTEMS OR CONFIGURATIONS
- INCORRECT FILE HASH COMPUTATION
- FAILURE TO PROPERLY HANDLE LARGE NUMBERS OF FILES

#### 3. RECOMMENDATIONS

THE USER IS STRONGLY ADVISED TO:

- USE THE SOFTWARE ONLY FOR TESTING AND EVALUATION PURPOSES
- NEVER USE THE SOFTWARE WITH CRITICAL OR IRREPLACEABLE DATA
- ALWAYS MAINTAIN COMPLETE AND VERIFIED BACKUPS
- TEST THE SOFTWARE THOROUGHLY IN A SAFE ENVIRONMENT FIRST
- VERIFY ALL ACTIONS AND SELECTIONS BEFORE EXECUTING THEM
- REPORT ANY ISSUES OR UNEXPECTED BEHAVIOR TO THE AUTHOR
- READ THE DOCUMENTATION CAREFULLY BEFORE USE

---

### 👤 Author

**Alexander Suvorov** (@smartlegionlab)

- GitHub: [@smartlegionlab](https://github.com/smartlegionlab)
- Project: [Smart Pip Collector](https://github.com/smartlegionlab/smart-pip-collector)

### 📄 License

[BSD 3-Clause License](LICENSE)